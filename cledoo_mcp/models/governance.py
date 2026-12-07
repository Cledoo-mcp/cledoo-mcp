# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""The governance pipeline. ONE ordered override of the gateway seam:

    suspension -> read-only -> scopes -> guardrails -> policy -> quotas
        -> super()._execute_tool() -> masking -> (finally) audit

Cross-feature rules live HERE, visibly:
- audit records everything, including denials and errors;
- masking runs before audit capture (the log must not leak PII);
- results carrying the __mcp_content__ sentinel bypass masking and are
  audited as metadata only;
- governance checks fail CLOSED (ToolError subclasses, stable codes,
  seam ABI unchanged); bookkeeping fails OPEN (savepoint + log).

Guardrails (Settings > MCP Server > AI access mode) are a fixed, small
set of limits on what an AI connection may do on its own:
- no outbound communication (see models/outbound.py);
- no change to security settings or automations (GUARD_PROTECTED_MODELS);
- no write matched by a policy rule with verdict "guard".
They apply to every connection in mode "guarded", to every connection
whose user is NOT in the MCP Superpower group in mode "superpower", and
to nobody in mode "full" (the default)."""
import hashlib
import json
import logging
import time
from types import SimpleNamespace
from datetime import timedelta

from odoo import fields, models

from odoo.addons.cledoo_mcp.lib.tools import (
    TOOLS, ToolAccessError, ToolError, ToolInvalidParamsError)
from odoo.addons.cledoo_mcp.models.gateway import UnknownToolError
from ..lib.params import get_param

_logger = logging.getLogger(__name__)

# Governance tools served on top of the base registry.
# name -> (fn(gateway, req) -> dict, inputSchema, annotations)
GOVERNANCE_TOOLS = {}

GUARD_MODE_PARAM = "cledoo_mcp.guard_mode"
SUPERPOWER_GROUP = "cledoo_mcp.group_superpower"

# Under guardrails an AI connection may not write to the models that
# define what it is allowed to do (its own guardrails, access rights,
# credentials) nor to the ones that run code or send mail later, outside
# the pipeline (automations). Every model named "mcp.*" is protected too.
GUARD_PROTECTED_MODELS = frozenset({
    "ir.config_parameter", "res.groups", "res.users.apikeys",
    "ir.rule", "ir.model.access", "ir.access", "ir.model", "ir.model.fields",
    "ir.actions.server", "ir.cron", "base.automation",
    "ir.ui.view", "ir.actions.report", "ir.module.module",
    "auth.oauth.provider",
})
# res.users fields that change group membership or take an account over
# (the reified in_group_N / sel_groups_N_M fields of Odoo 18 are matched
# by prefix below).
_USER_GUARDED_FIELDS = frozenset({
    "groups_id", "group_ids", "all_group_ids", "password", "new_password"})
# Parameters of this module: never writable through MCP, in any mode.
_OWN_PARAM_PREFIX = "cledoo_mcp."
_TRUTHY = ("true", "1", "yes", "on")
# Arguments that carry field paths and must be lists.
_LIST_ARGS = ("fields", "groupby", "aggregates")

# Base tools that inline field data into an encoded payload
# (content_base64) the result-side key-strip cannot reach. Their
# request must be sanitized instead (drop denied fields from the
# explicit `fields` arg) or the call denied.
BLOB_TOOLS = frozenset({"export_records"})

# print_report/read_resource take no `model` argument by design (see
# lib/tools.py); _derive_blob_model() below resolves one from their own
# arguments so model-scope/field-deny/default-deny policy still applies
# to them. When resolution fails (malformed uri,
# unknown report, an attachment not linked to any record...) req.model
# stays None — these two must still fail CLOSED under default-deny
# rather than silently skip policy like a genuinely model-less tool
# (whoami, list_models...) is allowed to.
BLOB_MODEL_LESS_TOOLS = frozenset({"read_resource", "print_report"})


def _touched_fields(values):
    """Top-level keys of a `values` dict, plus field names touched
    by nested x2many create/update commands: (0, _, {...}) and
    (1, _, {...}) carry a nested values dict that a denied field can
    hide in (e.g. child_ids: [(0, 0, {"phone": "..."})]) — recursed,
    since a nested create can itself nest further x2many commands.
    Delete/link/unlink commands ((2,_,_), (3,_,_), (4,_,_), (5,_,_),
    (6,_,ids)) carry no field dict and are not inspected."""
    touched = set()
    if not isinstance(values, dict):
        return touched
    for key, val in values.items():
        touched.add(key)
        if isinstance(val, (list, tuple)):
            for cmd in val:
                if (isinstance(cmd, (list, tuple)) and len(cmd) == 3
                        and cmd[0] in (0, 1) and isinstance(cmd[2], dict)):
                    touched |= _touched_fields(cmd[2])
    return touched


class ToolRequest:
    """Mutable per-call state threaded through the pipeline stages."""

    def __init__(self, uid, tool, args, context, annotations):
        self.uid = uid
        self.tool = tool
        self.args = args or {}
        self.context = context or {}
        self.annotations = annotations or {}
        self.principal = (context or {}).get("principal") or {}
        self.model = (args or {}).get("model")
        self.outcome = "ok"
        self.code = None
        self.rule_id = None            # enforcing policy rule that denied
        self.would_deny_rule_id = None  # dry-run rule that would have
        self.guarded = False            # guardrails apply to this call
        self.duration_ms = 0
        self.strip_fields = set()       # field names policy strips from results
        self.mask_fields = {}           # {field: strategy} masked on req.model
        self.principal_key = self._default_principal_key()
        self.blob_field = None          # read_resource's target field, if derivable

    def _default_principal_key(self):
        """Key without database access. For OAuth the pipeline replaces
        it with the stable grant key (see _stable_principal_key)."""
        p = self.principal
        if p.get("kind") == "oauth" and p.get("token_id"):
            return "token:%s" % p["token_id"]
        return "apikey:%s" % (p.get("apikey_id") or p.get("uid"))

    @property
    def operation(self):
        if self.annotations.get("readOnlyHint"):
            return "read"
        if self.annotations.get("destructiveHint"):
            return "unlink"
        return "write"


class McpGatewayGovernance(models.AbstractModel):
    _inherit = "mcp.gateway"

    # -- pipeline ---------------------------------------------------------

    def _execute_tool(self, uid, tool_name, arguments, context=None):
        annotations = self._tool_annotations(tool_name)
        req = ToolRequest(uid, tool_name, arguments, context, annotations)
        req.principal_key = self._stable_principal_key(req)
        self._derive_blob_model(req)
        req.guarded = self._guardrails_apply(uid)
        started = time.monotonic()
        try:
            self._normalize_list_args(req)
            self._check_suspension(req)
            self._check_readonly(req)
            self._check_scopes(req)
            self._check_guard_protected(req)
            try:
                self._check_policy(req)
            except ToolAccessError as exc:
                # Stamp the denial-explainer ui:// hint on every policy
                # denial so MCP Apps clients can render a "denied by rule
                # X" card instead of bare error text. Suspension/scope
                # denials above are deliberately not covered — those
                # aren't policy-rule outcomes the card explains.
                exc.meta = {"ui": {
                    "resourceUri": "ui://cledoo/denial-explainer"}}
                raise
            self._load_masks(req)
            self._check_related(req)
            self._check_quota(req)
            self._sanitize_strips(req)
            result = self._dispatch_tool(uid, tool_name, arguments, context,
                                        req)
            return self._mask(req, result)
        except ToolError as exc:
            req.outcome = ("denied" if isinstance(exc, ToolAccessError)
                           else "error")
            req.code = exc.code
            raise
        except UnknownToolError:
            req.outcome = "error"
            req.code = "unknown_tool"
            raise
        except Exception:
            req.outcome = "error"
            req.code = "internal"
            raise
        finally:
            req.duration_ms = int((time.monotonic() - started) * 1000)
            self._audit(req)

    def _derive_blob_model(self, req):
        """read_resource/print_report carry no `model` argument, so
        without this step they evade every model-scoped check downstream
        (scopes' model list, policy's model_pattern/field-deny/default-
        deny). Parse what's derivable from the tool's own arguments;
        `req.model`/`req.blob_field` stay None when it truly can't be
        resolved (BLOB_MODEL_LESS_TOOLS then still fails closed under
        default-deny in `_check_policy`, see its docstring)."""
        if req.tool == "read_resource":
            uri = str(req.args.get("uri") or "")
            prefix = "odoo://"
            if not uri.startswith(prefix):
                return
            parts = uri[len(prefix):].split("/")
            if parts[0] == "record" and len(parts) == 4:
                req.model = parts[1]
                req.blob_field = parts[3]
            elif parts[0] == "attachment" and len(parts) == 2 \
                    and parts[1].isdigit():
                att = self.env["ir.attachment"].sudo().browse(
                    int(parts[1])).exists()
                if att and att.res_model:
                    req.model = att.res_model
                    if att.res_field:
                        # Binary(attachment=True)/image fields are stored
                        # as ir.attachment rows with res_field set: the
                        # attachment uri is a second door to the same
                        # field bytes, so the field-deny blob guard must
                        # see the field here too.
                        req.blob_field = att.res_field
        elif req.tool == "print_report":
            # Same resolution as the tool itself will use (lib/tools.py):
            # reimplementing it here would let the two drift and reopen
            # the policy gap for uri forms only one of them understands.
            from odoo.addons.cledoo_mcp.lib.tools import _resolve_report
            rep = _resolve_report(self.env, req.args.get("report_ref") or "")
            if rep:
                req.model = rep.model

    def _tool_annotations(self, tool_name):
        if tool_name in GOVERNANCE_TOOLS:
            return GOVERNANCE_TOOLS[tool_name][2]
        entry = TOOLS.get(tool_name)
        return entry[2] if entry else {}

    def _dispatch_tool(self, uid, tool_name, arguments, context, req):
        if tool_name in GOVERNANCE_TOOLS:
            return GOVERNANCE_TOOLS[tool_name][0](self, req)
        gw = self
        if req.guarded and req.operation != "read":
            # Trusted stamp read by the outbound guard (models/outbound.py)
            # at ORM level, whatever path the tool takes to reach mail.
            gw = self.with_context(cledoo_mcp_agent=req.principal_key)
        return super(McpGatewayGovernance, gw)._execute_tool(
            uid, tool_name, arguments, context=context)

    def _list_tools(self, uid=None):
        tools = super()._list_tools(uid=uid)
        # Keep a readonly instance's tools/list consistent with what
        # _check_readonly will actually let through.
        readonly = self._readonly_mode()
        if readonly:
            tools = [t for t in tools if t["annotations"].get("readOnlyHint")]
        for name, (fn, schema, annotations) in GOVERNANCE_TOOLS.items():
            if readonly and not annotations.get("readOnlyHint"):
                continue
            descriptor = {
                "name": name,
                "description": " ".join((fn.__doc__ or name).split()),
                "inputSchema": schema,
                "annotations": annotations,
            }
            # Descriptor-side ui hint, only for tools with a stable 1:1
            # result->template mapping; the denial explainer is result-
            # conditional and is stamped on the error itself.
            if name == "mcp_analytics":
                descriptor["_meta"] = {
                    "ui": {"resourceUri": "ui://cledoo/analytics-snapshot"}}
            tools.append(descriptor)
        return tools

    # -- pipeline stages ---------------------------------------------------

    def _check_suspension(self, req):
        """Kill-switch: an active suspension blocks the principal for
        every tool. First check in the pipeline — a suspended scraper
        must not even reach policy evaluation."""
        susp = self.env["mcp.principal.suspension"].sudo().search(
            [("principal_key", "=", req.principal_key),
             ("active", "=", True)], limit=1)
        if susp:
            raise ToolAccessError(
                "This MCP connection is suspended (%s). An administrator "
                "can lift the suspension in Odoo: MCP > Alerts."
                % (susp.reason or "behavior alert"))

    def _readonly_mode(self):
        """Global read-only switch (system parameter
        `cledoo_mcp.readonly`)."""
        return self._param_true("cledoo_mcp.readonly")

    def _check_readonly(self, req):
        """Global kill-switch for write tools (Settings > MCP Server >
        Read-only mode). Annotation-driven: a tool is a write tool unless
        its MCP annotation says readOnlyHint. Checked right after
        suspension, before scopes, so a readonly instance never reaches
        per-connection scope/policy evaluation for a call it is going to
        refuse anyway."""
        if req.annotations.get("readOnlyHint"):
            return
        if self._readonly_mode():
            raise ToolAccessError(
                "MCP is in read-only mode: write tools are disabled by"
                " the administrator (Odoo Settings > MCP Server >"
                " Read-only mode).")

    def _check_scopes(self, req):
        """OAuth-token and API-key consent scopes.
        Readonly grant blocks write/unlink tools; a model list blocks
        out-of-list models. Tools without a model argument (whoami,
        list_models...) pass the model check."""
        readonly, models_csv = self._principal_scopes(req)
        if readonly and req.operation != "read":
            raise ToolAccessError(
                "This connection was granted read-only access on the "
                "consent screen; write tools are not available.")
        if models_csv and req.model:
            allowed = {m.strip() for m in models_csv.split(",") if m.strip()}
            if req.model not in allowed:
                raise ToolAccessError(
                    "This connection is limited to: %s."
                    % ", ".join(sorted(allowed)))

    def _principal_scopes(self, req):
        """(readonly: bool, models_csv: str|False) for the principal."""
        p = req.principal
        if p.get("kind") == "oauth" and p.get("token_id"):
            tok = self.env["mcp.oauth.token"].sudo().browse(p["token_id"])
            if tok.exists():
                return tok.scope_readonly, tok.scope_models
        if p.get("kind") == "apikey" and p.get("apikey_id"):
            key = self.env["res.users.apikeys"].sudo().browse(p["apikey_id"])
            if key.exists():
                return key.mcp_readonly, key.mcp_models
        return False, False

    def _consent_scope_vals(self, kw):
        """Map the consent-form fields (radio mcp_scope=full|readonly,
        hidden mcp_scope_models csv) to oauth-code columns."""
        vals = super()._consent_scope_vals(kw)
        scope = kw.get("mcp_scope") or "full"
        vals.update({
            "scope_readonly": scope == "readonly",
            "scope_models": (kw.get("mcp_scope_models") or "").strip() or False,
        })
        return vals

    # -- guardrails --------------------------------------------------------

    def _guardrails_apply(self, uid):
        """Whether the guardrails bind a call made as `uid`. Mode "full"
        (default, also when the parameter is absent): never. "guarded":
        always. "superpower": always, except for members of the MCP
        Superpower group. Any other stored value fails CLOSED."""
        mode = get_param(self.env["ir.config_parameter"].sudo(),
            GUARD_MODE_PARAM) or "full"
        if mode == "full":
            return False
        if mode == "superpower":
            user = self.env["res.users"].sudo().browse(uid)
            return not (user.exists() and user.has_group(SUPERPOWER_GROUP))
        return True

    def _check_guard_protected(self, req):
        """An AI connection may not rewrite its own limits.

        In EVERY mode: no write/delete on the MCP models themselves
        (rules, masks, quotas, suspensions, audit rows...) nor on this
        module's system parameters — otherwise the connection a rule
        governs could simply switch the rule off.

        Under guardrails, additionally: no write/delete on the models
        that hold access rights, credentials, automations or code
        (GUARD_PROTECTED_MODELS), and no res.users write that touches
        group membership or a password. Nested x2many commands are
        checked on their own model by _check_related."""
        if req.operation == "read" or not req.model:
            return
        self._deny_if_protected(
            req, req.model, _touched_fields(req.args.get("values") or {}),
            record_id=req.args.get("record_id"),
            values=req.args.get("values"))

    def _deny_if_protected(self, req, model, touched, record_id=None,
                           values=None):
        blocked = model.startswith("mcp.")
        if not blocked and model == "ir.config_parameter" \
                and not req.guarded:
            blocked = self._targets_own_param(record_id, values)
        if not blocked and req.guarded:
            blocked = model in GUARD_PROTECTED_MODELS
            if not blocked and model == "res.users":
                blocked = any(
                    f in _USER_GUARDED_FIELDS or f.startswith(
                        ("in_group_", "sel_groups_"))
                    for f in touched)
        if blocked:
            raise ToolAccessError(
                "Blocked: an AI connection may not change MCP settings%s "
                "(%s). A person can do it in Odoo."
                % (", security settings or automations" if req.guarded
                   else "", model))

    def _targets_own_param(self, record_id, values):
        """Whether an ir.config_parameter write aims at one of this
        module's parameters (by the key being written, or by the key of
        the row being changed)."""
        key = values.get("key") if isinstance(values, dict) else None
        if isinstance(key, str) and key.startswith(_OWN_PARAM_PREFIX):
            return True
        try:
            rec_id = int(record_id)
        except (TypeError, ValueError):
            return False
        param = self.env["ir.config_parameter"].sudo().browse(rec_id).exists()
        return bool(param and (param.key or "").startswith(_OWN_PARAM_PREFIX))

    def _param_true(self, key):
        """Tolerant boolean read of a security switch: a hand-set "true"
        or "1" must switch it ON, not silently fail open."""
        val = get_param(self.env["ir.config_parameter"].sudo(), key)
        return str(val or "").strip().lower() in _TRUTHY

    def _stable_principal_key(self, req):
        """OAuth access tokens rotate at every refresh (new row, new
        id): keying suspension, quotas and policy on the row id would
        let a client shed all three by refreshing. Key on the token
        family instead (pair_id is stable across the lineage), hashed
        because the raw value has no business in logs or screens."""
        p = req.principal
        if p.get("kind") == "oauth" and p.get("token_id"):
            tok = self.env["mcp.oauth.token"].sudo().browse(p["token_id"])
            if tok.exists() and tok.pair_id:
                return "token:%s" % hashlib.sha256(
                    tok.pair_id.encode()).hexdigest()[:12]
        return req.principal_key

    def _normalize_list_args(self, req):
        """Field-path arguments must be lists: the request-side checks
        below iterate them, and a dict or scalar would slip past (a tool
        would still iterate a dict's keys)."""
        if not isinstance(req.args, dict):
            return
        for arg in _LIST_ARGS:
            val = req.args.get(arg)
            if val is None or isinstance(val, list):
                continue
            if isinstance(val, tuple):
                req.args[arg] = list(val)
            elif isinstance(val, str):
                req.args[arg] = [val]
            else:
                raise ToolInvalidParamsError(
                    "%s must be a list of strings" % arg)

    # -- relational paths --------------------------------------------------

    def _walk_path(self, model_name, path):
        """(model, field) for each component of a '.'- or '/'-separated
        field path, following relations. Stops at the first component
        that is not a relational field of a known model."""
        hops = []
        model = self.env[model_name] if model_name in self.env else None
        for part in str(path).replace("/", ".").split("."):
            part = part.split(":")[0].strip()
            if model is None or not part:
                break
            hops.append((model._name, part))
            field = model._fields.get(part)
            comodel = getattr(field, "comodel_name", None)
            model = self.env[comodel] if comodel and comodel in self.env \
                else None
        return hops

    def _domain_hops(self, model_name, domain, out):
        if not isinstance(domain, (list, tuple)):
            return
        for term in domain:
            if not (isinstance(term, (list, tuple)) and term
                    and isinstance(term[0], str)):
                continue
            hops = self._walk_path(model_name, term[0])
            if len(hops) > 1 or (len(term) >= 3
                                 and isinstance(term[2], (list, tuple))):
                out.extend(hops)
            if len(term) >= 3 and isinstance(term[2], (list, tuple)) \
                    and hops and str(term[1]) in ("any", "not any"):
                model = self.env[hops[-1][0]]
                field = model._fields.get(hops[-1][1])
                comodel = getattr(field, "comodel_name", None)
                if comodel:
                    self._domain_hops_all(comodel, term[2], out)

    def _domain_hops_all(self, model_name, domain, out):
        """Sub-domain of an any/not any term: every left operand counts,
        single components included (they are fields of ANOTHER model)."""
        if not isinstance(domain, (list, tuple)):
            return
        for term in domain:
            if isinstance(term, (list, tuple)) and term \
                    and isinstance(term[0], str):
                out.extend(self._walk_path(model_name, term[0]))
                self._domain_hops(model_name, [term], out)

    def _read_hops(self, req):
        """Every (model, field) reached through a multi-component path
        in fields / groupby / aggregates / domain / order."""
        hops = []
        args = req.args if isinstance(req.args, dict) else {}
        for arg in _LIST_ARGS:
            for spec in args.get(arg) or []:
                walked = self._walk_path(req.model, spec)
                if len(walked) > 1:
                    hops.extend(walked)
        self._domain_hops(req.model, args.get("domain"), hops)
        order = args.get("order")
        if isinstance(order, str):
            for part in order.split(","):
                token = part.strip().split(" ")[0]
                walked = self._walk_path(req.model, token) if token else []
                if len(walked) > 1:
                    hops.extend(walked)
        return hops

    def _write_hops(self, model_name, values, out):
        """Nested x2many commands in a `values` dict: (comodel,
        operation, touched fields) for each, recursively. (0,_,{}) and
        (1,_,{}) write the comodel; (2,_,_) deletes a comodel record."""
        if not isinstance(values, dict) or model_name not in self.env:
            return
        model = self.env[model_name]
        for key, val in values.items():
            field = model._fields.get(key)
            comodel = getattr(field, "comodel_name", None)
            if not comodel or not isinstance(val, (list, tuple)):
                continue
            for cmd in val:
                if not (isinstance(cmd, (list, tuple)) and cmd):
                    continue
                if cmd[0] in (0, 1) and len(cmd) == 3 \
                        and isinstance(cmd[2], dict):
                    out.append((comodel, "write", set(cmd[2])))
                    self._write_hops(comodel, cmd[2], out)
                elif cmd[0] == 2:
                    out.append((comodel, "unlink", set()))

    def _check_related(self, req):
        """Scopes, policy, masks and the protected-model rule are decided
        on the call's top-level model, but Odoo data is a graph: an
        export path ('partner_id/email'), a dotted domain, order or
        aggregate, or a nested x2many command reaches OTHER models. Each
        model reached that way goes through the same decisions here; a
        path cannot be partially redacted, so anything a rule would
        strip or mask is refused instead."""
        if not req.model or req.model not in self.env:
            return
        touched = {}     # model -> {"read": fields, "write": fields, ...}
        for model, field in self._read_hops(req):
            touched.setdefault(model, {}).setdefault("read", set()).add(field)
        writes = []
        self._write_hops(req.model, req.args.get("values"), writes)
        for model, operation, fields_ in writes:
            touched.setdefault(model, {}).setdefault(
                operation, set()).update(fields_)
            self._deny_if_protected(req, model, fields_)
        if not touched:
            return
        _readonly, models_csv = self._principal_scopes(req)
        allowed = ({m.strip() for m in models_csv.split(",") if m.strip()}
                   if models_csv else None)
        default_deny = self._param_true("cledoo_mcp.policy_default_deny")
        Policy = self.env["mcp.policy"]
        Mask = self.env["mcp.mask.rule"]
        for model, by_op in touched.items():
            if model == req.model:
                # Same model reached through a path ('self/phone',
                # 'parent_id.child_ids.phone'): the top-level decision
                # stands, only the field rules need re-checking.
                fields_ = set().union(*by_op.values())
                if fields_ & (req.strip_fields | set(req.mask_fields)):
                    raise ToolAccessError(
                        "Denied by policy: a field path references a "
                        "blocked or masked field on %s." % model)
                continue
            if allowed is not None and model not in allowed:
                raise ToolAccessError(
                    "This connection is limited to: %s (the call also "
                    "reaches %s)." % (", ".join(sorted(allowed)), model))
            for operation, fields_ in by_op.items():
                sub = SimpleNamespace(principal_key=req.principal_key,
                                      model=model, operation=operation)
                rule = Policy._first_match(self.env, sub,
                                           guarded=req.guarded)
                if not rule:
                    if default_deny:
                        raise ToolAccessError(
                            "Denied by policy: no rule allows %s on %s "
                            "(default-deny is on)." % (operation, model))
                elif rule.verdict in ("deny", "guard") or (
                        fields_ & rule._denied_fields()):
                    if rule.mode == "dry_run":
                        req.would_deny_rule_id = rule.id
                    else:
                        req.rule_id = rule.id
                        raise ToolAccessError(
                            'Denied by policy rule "%s" (the call reaches '
                            "%s)." % (rule.name, model))
                if operation == "read" and fields_ & set(
                        Mask._masked_fields(model)):
                    raise ToolAccessError(
                        "Denied: a field path references a masked field "
                        "on %s." % model)

    # -- policy ------------------------------------------------------------

    def _check_policy(self, req):
        """First matching mcp.policy rule decides.
        Model-less tools (whoami, list_models, health) are never policy-
        blocked: rules are about data access, and denying the catalog
        would only blind the LLM. read_resource/print_report LOOK
        model-less (no `model` argument) but are not — _derive_blob_model
        resolves their target model upfront; when it truly can't be
        resolved they still fall under default-deny below rather than
        skipping like a genuinely model-less tool."""
        default_deny = self._param_true("cledoo_mcp.policy_default_deny")
        if not req.model:
            if default_deny and req.tool in BLOB_MODEL_LESS_TOOLS:
                raise ToolAccessError(
                    "Denied by policy: could not determine the target "
                    "model for %s (default-deny is on)." % req.tool)
            return
        # Guard-verdict rules are transparent (skipped) for calls the
        # guardrails do not bind — see mcp.policy._first_match.
        matched = self.env["mcp.policy"]._first_match(
            self.env, req, guarded=req.guarded) or None
        if matched is None:
            if default_deny:
                raise ToolAccessError(
                    "Denied by policy: no rule allows %s on %s "
                    "(default-deny is on)." % (req.operation, req.model))
            return
        would_deny = None
        if matched.verdict == "deny":
            would_deny = matched
        elif matched.verdict == "guard":
            would_deny = matched
        elif matched.verdict == "allow":
            denied = matched._denied_fields()
            if denied:
                if req.operation == "read":
                    req.strip_fields |= denied
                else:
                    touched = _touched_fields(req.args.get("values") or {})
                    hit = denied & touched
                    if hit:
                        would_deny = matched
        if would_deny is not None:
            if would_deny.mode == "dry_run":
                req.would_deny_rule_id = would_deny.id
                return
            req.rule_id = would_deny.id
            if would_deny.verdict == "guard":
                raise ToolAccessError(
                    'Blocked by guardrail "%s": an AI connection may not '
                    "do this on its own. A person can do it in Odoo."
                    % would_deny.name)
            raise ToolAccessError(
                'Denied by policy rule "%s".' % would_deny.name)
        if req.blob_field and req.blob_field in req.strip_fields:
            # A binary field pulled through read_resource has no result
            # dict for the field-strip to reach into (it comes back as
            # __mcp_content__ raw bytes, masking/strips are sentinel-
            # skipped) — a field-denied blob must be refused pre-
            # execution instead of leaking through the blob.
            req.rule_id = matched.id
            raise ToolAccessError(
                'Denied by policy: field "%s" is blocked on %s and '
                "cannot be redacted from a binary read."
                % (req.blob_field, req.model))
        req.rule_id = matched.id if matched.verdict != "allow" else None

    def _check_quota(self, req):
        """Daily budgets, counted from today's audit rows for this
        principal. Denials don't consume budget (outcome filter keeps
        ok/error rows only — a blocked client retrying must not dig
        itself deeper)."""
        quotas = self.env["mcp.quota"]._for_principal(req.principal_key)
        if not quotas:
            return
        Audit = self.env["mcp.audit.log"].sudo()
        base_domain = [
            ("principal_key", "=", req.principal_key),
            ("create_date", ">=", fields.Date.today().strftime(
                "%Y-%m-%d 00:00:00")),
            ("outcome", "in", ("ok", "error")),
        ]
        calls_today = Audit.search_count(base_domain)
        writes_today = Audit.search_count(
            base_domain + [("operation", "in", ("write", "unlink"))])
        for quota in quotas:
            if quota.daily_calls and calls_today >= quota.daily_calls:
                raise ToolAccessError(
                    'Daily MCP quota "%s" reached (%d calls). Resets at '
                    'midnight UTC.' % (quota.name, quota.daily_calls))
            if (quota.daily_writes and req.operation != "read"
                    and writes_today >= quota.daily_writes):
                raise ToolAccessError(
                    'Daily MCP write quota "%s" reached (%d writes). '
                    'Resets at midnight UTC.' % (quota.name,
                                                 quota.daily_writes))

    def _mask(self, req, result):
        result = self._apply_strips(req, result)
        result = self._apply_masks(req, result)
        return result

    def _apply_masks(self, req, result):
        """PII masking, RESULT side, post-execute / pre-audit: the audit
        log must never store an unmasked value. Sentinel-safe like
        _apply_strips; shares its tree-walker (_walk_tree)."""
        if not req.model:
            return result
        if isinstance(result, dict) and "__mcp_content__" in result:
            return result
        from odoo.addons.cledoo_mcp.models.mask_rule import _mask_value
        masked = req.mask_fields
        if not masked:
            return result
        return self._walk_tree(
            result, lambda k, v: (True, _mask_value(v, masked[k])
                                  if k in masked else v))

    def _sanitize_strips(self, req):
        """Policy field-strip, REQUEST side (runs just before dispatch).
        The result-side key-strip only reaches dict keys, so any request
        shape that can carry a denied field's data (or act as an oracle
        on it) must be handled here, fail closed:

        - blob payloads (export_records CSV/XLSX): denied fields are
          removed from the explicit `fields` list before the tool runs;
          if nothing remains, or a blob tool has no `fields` list to
          sanitize, the call is denied;
        - aggregation (aggregate_records): result keys are the SPEC
          strings ("phone:max" != "phone"), so the result-strip never
          matches, and max/min on a char field returns exact values —
          any `groupby`/`aggregates` spec whose base field path touches
          a denied field (dotted paths included) denies the call.
          Denying rather than trimming is deliberate: silently dropping
          an aggregate would change analytics semantics;
        - `domain`/`order` oracle: domain=[["phone","like","+3312%"]]
          reconstructs a denied value character by character — any
          domain triplet or order term referencing a denied field path
          denies the call.

        Masked fields get the same request-side treatment: masking only
        rewrites result dict values, so an export file, an aggregate or
        a domain probe would otherwise return or reveal the clear value.

        The result-side strip stays on as defense in depth."""
        blocked = self._blocked_fields(req)
        if not blocked:
            return
        for arg in ("groupby", "aggregates"):
            specs = req.args.get(arg)
            if isinstance(specs, (list, tuple)):
                for spec in specs:
                    self._deny_if_path_stripped(
                        req, str(spec).split(":")[0], arg)
        self._check_domain_oracle(req, req.args.get("domain"))
        order = req.args.get("order")
        if isinstance(order, str):
            for part in order.split(","):
                token = part.strip().split(" ")[0].split(":")[0]
                if token:
                    self._deny_if_path_stripped(req, token, "order")
        fields_arg = req.args.get("fields")
        if isinstance(fields_arg, list):
            # A blob payload cannot be masked after the fact: masked
            # fields leave an export; elsewhere the result is masked.
            drop = blocked if req.tool in BLOB_TOOLS else req.strip_fields
            kept = [f for f in fields_arg
                    if not isinstance(f, str) or f not in drop]
            if kept != fields_arg:
                if not kept:
                    raise ToolAccessError(
                        "Denied by policy: every requested field on %s "
                        "is blocked." % req.model)
                # req.args aliases the dict handed to _dispatch_tool, so
                # the executed tool sees the sanitized list.
                req.args["fields"] = kept
        elif req.tool in BLOB_TOOLS:
            raise ToolAccessError(
                "Denied by policy: %s inlines field data in its payload "
                "and there is no fields list to sanitize." % req.tool)

    def _check_domain_oracle(self, req, domain):
        """Walk a domain (list of triplets, possibly with prefix
        operators "&"/"|"/"!") and deny on any denied-field reference,
        recursing into nested sub-domains carried by "any"/"not any"
        triplets (e.g. [["child_ids", "any", [["phone", "like",
        "..."]]]]) — otherwise the sub-domain evades the check entirely
        while still oracle-probing the denied field."""
        if not isinstance(domain, (list, tuple)):
            return
        for term in domain:
            # skip prefix operators "&" "|" "!"
            if not (isinstance(term, (list, tuple)) and term
                    and isinstance(term[0], str)):
                continue
            self._deny_if_path_stripped(req, term[0], "domain")
            if len(term) >= 3 and isinstance(term[2], (list, tuple)):
                self._check_domain_oracle(req, term[2])

    def _deny_if_path_stripped(self, req, path, where):
        """Deny when any component of a (possibly dotted) field path is
        a policy-denied field: "phone", "parent_id.phone"..."""
        blocked = self._blocked_fields(req)
        if any(part in blocked
               for part in path.replace("/", ".").split(".")):
            raise ToolAccessError(
                "Denied by policy: %s references a blocked field on %s."
                % (where, req.model))

    def _blocked_fields(self, req):
        """Fields of the call's model that must not be probed or
        exported: policy-denied plus masked."""
        return req.strip_fields | set(req.mask_fields)

    def _load_masks(self, req):
        """Resolve the mask rules of the call's model once, and refuse
        the two tools whose output cannot be masked at all: a rendered
        report and a raw binary field."""
        if not req.model:
            return
        req.mask_fields = self.env["mcp.mask.rule"]._masked_fields(req.model)
        if not req.mask_fields:
            return
        if req.tool == "print_report":
            raise ToolAccessError(
                "Denied: %s has masked fields and a rendered report "
                "cannot be masked." % req.model)
        if req.blob_field and req.blob_field in req.mask_fields:
            raise ToolAccessError(
                'Denied: field "%s" is masked on %s and cannot be masked '
                "in a binary read." % (req.blob_field, req.model))

    def _apply_strips(self, req, result):
        """Remove policy-denied fields from read results. Sentinel-safe:
        binary content blocks pass through untouched."""
        if not req.strip_fields:
            return result
        if isinstance(result, dict) and "__mcp_content__" in result:
            return result
        return self._walk_tree(
            result, lambda k, v: (k not in req.strip_fields, v))

    def _walk_tree(self, node, visit):
        """Generic dict/list recursive-descent walker, shared with
        `_apply_masks`. `visit(key, value) -> (keep, new_value)` is
        called for every dict entry: `keep=False` drops the key
        (field-strip use), `keep=True` with a transformed `new_value`
        rewrites it in place (masking use). Lists are walked
        element-wise; scalars pass through untouched."""
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                keep, v = visit(k, v)
                if keep:
                    out[k] = self._walk_tree(v, visit)
            return out
        if isinstance(node, list):
            return [self._walk_tree(v, visit) for v in node]
        return node

    # -- audit -------------------------------------------------------------

    def _audit(self, req):
        """Bookkeeping: never raises, own savepoint. Quotas count and
        analytics aggregate over these rows.

        Same savepoint + catch-all contract as base `_track()`: the row
        rides the same cursor/transaction as the tool call it describes,
        so it is committed together with the request once this method
        returns (or rolled back if something later in the SAME request
        rolls the whole transaction back). It deliberately runs OUTSIDE
        the tool's own write-protecting savepoint (base
        `mcp.gateway._execute_tool`, models/gateway.py in cledoo_mcp) —
        that savepoint only wraps the actual tool call, not this
        pipeline's governance/bookkeeping stages — so a denied or failed
        call still gets audited even though the tool's own half-applied
        writes were discarded. This method's own nested savepoint exists
        only so an unexpected DB error while writing the audit row can't
        abort the caller's transaction; a plain unprotected `create()`
        here would risk exactly that."""
        try:
            with self.env.cr.savepoint():
                args = req.args if isinstance(req.args, dict) else {}
                res_ids = args.get("record_id") or args.get("ids") or ""
                if isinstance(res_ids, list):
                    res_ids = ",".join(str(i) for i in res_ids)
                arg_fields = sorted(args)
                fields_arg = args.get("fields")
                if isinstance(fields_arg, list):
                    arg_fields += ["fields:%s" % f for f in fields_arg]
                p = req.principal
                self.env["mcp.audit.log"].sudo().create({
                    "principal_key": req.principal_key,
                    "kind": p.get("kind"),
                    "token_id": p.get("token_id") or 0,
                    "apikey_id": p.get("apikey_id") or 0,
                    "user_id": req.uid,
                    "tool": req.tool,
                    "model": req.model,
                    "operation": req.operation or "read",
                    "res_ids": str(res_ids),
                    "arg_fields": json.dumps(arg_fields)[:2000],
                    "duration_ms": req.duration_ms,
                    "outcome": req.outcome,
                    "code": req.code,
                    "policy_rule_id": req.rule_id,
                    "would_deny_rule_id": req.would_deny_rule_id,
                    "session_id": req.context.get("session_id"),
                    "remote_addr": req.context.get("remote_addr"),
                })
        except Exception:
            _logger.exception("mcp audit write failed (ignored)")


def _with_app_meta(gw, payload, uri):
    """Stamp a tool result with the MCP Apps `_meta.ui.resourceUri`:
    clients that support MCP Apps render the ui:// document referenced
    here in-chat; others ignore `_meta` and show the plain text/JSON
    content — strictly progressive."""
    payload["__mcp_meta__"] = {"ui": {"resourceUri": uri}}
    return payload


# -- mcp_analytics tool -------------------------------------------------------

ANALYTICS_DEFAULT_DAYS = 30
ANALYTICS_MAX_DAYS = 365


def _tool_mcp_analytics(gw, req):
    """Get a snapshot of recent MCP/AI activity on this Odoo instance:
    total calls, allowed vs denied, behavior alerts, the busiest tools
    and the number of distinct AI connections (principals) active in
    the window. Call this when the user asks to see how AI agents have
    been using this system, wants a health check of MCP usage, or asks
    something like "show me AI activity" / "what has the AI been
    doing" — in clients that support MCP Apps the result renders as a
    dashboard card, not just numbers in text. Optional `days` (default
    30, capped at 365) sets the lookback window."""
    user = gw.env["res.users"].sudo().browse(req.uid)
    if not (user.exists() and user.has_group("base.group_system")):
        raise ToolAccessError(
            "mcp_analytics covers every AI connection of this Odoo "
            "instance and is reserved to administrators.")
    days = req.args.get("days")
    try:
        days = int(days) if days is not None else ANALYTICS_DEFAULT_DAYS
    except (TypeError, ValueError):
        days = ANALYTICS_DEFAULT_DAYS
    days = max(1, min(days, ANALYTICS_MAX_DAYS))
    Audit = gw.env["mcp.audit.log"].sudo()
    cutoff = fields.Datetime.now() - timedelta(days=days)
    domain = [("create_date", ">=", cutoff)]
    total = Audit.search_count(domain)
    denied = Audit.search_count(domain + [("outcome", "=", "denied")])
    alerts = gw.env["mcp.behavior.alert"].sudo().search_count(
        [("create_date", ">=", cutoff)])
    per_day = [
        {"date": str(day), "calls": count}
        for day, count in Audit._read_group(
            domain, groupby=["create_date:day"], aggregates=["__count"])
    ]
    top_tools = [
        {"tool": tool, "calls": count}
        for tool, count in Audit._read_group(
            domain, groupby=["tool"], aggregates=["__count"],
            order="__count desc")[:5]
    ]
    principals = len(Audit._read_group(domain, groupby=["principal_key"]))
    return _with_app_meta(gw, {
        "days": days,
        "total": total,
        "denied": denied,
        "allowed": total - denied,
        "alerts": alerts,
        "active_principals": principals,
        "top_tools": top_tools,
        "per_day": per_day,
    }, "ui://cledoo/analytics-snapshot")


GOVERNANCE_TOOLS["mcp_analytics"] = (
    _tool_mcp_analytics,
    {"type": "object",
     "properties": {"days": {
         "type": "integer",
         "description": "Lookback window in days (default 30, capped at "
                        "365)."}},
     "required": []},
    {"title": "MCP analytics snapshot", "readOnlyHint": True,
     "destructiveHint": False, "idempotentHint": True,
     "openWorldHint": False},
)
