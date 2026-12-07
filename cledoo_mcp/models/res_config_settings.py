# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from ..lib import params
from ..lib.params import get_param, set_param


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    mcp_enabled = fields.Boolean(
        string="Enable MCP Server",
        config_parameter="cledoo_mcp.enabled")
    mcp_rate_limit = fields.Integer(
        string="Rate limit (requests/minute)", default=120,
        config_parameter="cledoo_mcp.rate_limit",
        help="Per-connection request budget on /mcp. 0 disables the"
             " limiter. Approximate across workers; put a hard limit on"
             " your reverse proxy if you need a guarantee.")
    mcp_max_inline_mb = fields.Integer(
        string="Max inline size (MB)", default=5,
        config_parameter="cledoo_mcp.max_inline_mb",
        help="Ceiling for tools that inline a whole payload into the"
             " response (read_resource attachments/binaries, export_records"
             " files, print_report documents). Requests over this size are"
             " refused instead of loading the payload into memory — a guard"
             " against OOM and blown LLM context. Default 5 MB.")
    mcp_annotate_messages = fields.Boolean(
        string="Tag MCP chatter messages", default=True,
        config_parameter="cledoo_mcp.annotate_messages",
        help="Chatter messages created through MCP get a small 'MCP'"
             " badge with the client name, so humans can tell AI-written"
             " notes from human ones.")
    mcp_guard_mode = fields.Selection(
        [("full", "Full access"),
         ("guarded", "Guardrails"),
         ("superpower", "Guardrails, except MCP Superpower users")],
        string="AI access mode", default="full",
        config_parameter="cledoo_mcp.guard_mode",
        help="Full access: an AI connection can do everything its user"
             " can do in Odoo. Guardrails: an AI connection cannot"
             " message partners or followers, cannot change security"
             " settings or automations, and cannot do the writes your"
             " guardrail policy rules match. The third mode keeps the"
             " guardrails for everyone except the members of the MCP"
             " Superpower group.")
    mcp_superpower_user_ids = fields.Many2many(
        "res.users", string="MCP Superpower users",
        help="Their AI connections work without guardrails. Keep it to"
             " a few trusted people.")
    mcp_readonly = fields.Boolean(
        string="MCP read-only mode", default=False,
        config_parameter="cledoo_mcp.readonly",
        help="Block every write tool for all AI clients at once — the "
             "global kill-switch. Per-connection scopes offer finer "
             "control.")
    mcp_policy_default_deny = fields.Boolean(
        string="Policy: deny by default",
        config_parameter="cledoo_mcp.policy_default_deny",
        help="When on, an MCP call on a model that no policy rule "
             "explicitly allows is denied. Build the allow-list with "
             "dry-run rules and the simulator first.")
    mcp_audit_retention_days = fields.Integer(
        string="Audit retention (days)", default=180,
        config_parameter="cledoo_mcp.audit_retention_days",
        help="Audit rows older than this are dropped by autovacuum. "
             "0 keeps everything forever.")
    mcp_digest_email = fields.Char(
        string="Monthly digest recipient",
        config_parameter="cledoo_mcp.digest_email",
        help="Email address that receives the monthly AI activity report "
             "(calls, writes, denials, alerts). Empty disables the "
             "digest.")
    mcp_module_version = fields.Char(
        compute="_compute_mcp_module_version",
        string="MCP module version")
    mcp_endpoint_url = fields.Char(compute="_compute_mcp_endpoint_url")
    mcp_base_url_insecure = fields.Boolean(compute="_compute_mcp_endpoint_url")
    mcp_base_url_unfrozen = fields.Boolean(compute="_compute_mcp_endpoint_url")

    def _compute_mcp_module_version(self):
        """Manifest version of the RUNNING code — the truth the admin
        needs when checking what is deployed (ir.module.module's stored
        version goes stale after a code sync without -u)."""
        try:
            from odoo.modules.module import get_manifest
            version = get_manifest("cledoo_mcp").get("version", "?")
        except ImportError:
            from odoo.modules.module import load_manifest
            version = load_manifest("cledoo_mcp").get("version", "?")
        for rec in self:
            rec.mcp_module_version = version

    @api.depends("mcp_enabled")
    def _compute_mcp_endpoint_url(self):
        icp = self.env["ir.config_parameter"].sudo()
        base = (get_param(icp, "web.base.url") or "").rstrip("/")
        # Common on-prem misconfigurations that silently break the OAuth
        # discovery flow (metadata URLs derive from web.base.url):
        # - reverse proxy without proxy_mode -> base url stays http://
        # - no web.base.url.freeze -> each admin login rewrites the base url
        #   (e.g. to an internal IP), so the OAuth issuer changes under the
        #   client's feet. Surface both in Settings instead of letting the
        #   customer discover them as an opaque Claude connection failure.
        insecure = base.startswith("http://") and not any(
            h in base for h in ("localhost", "127.0.0.1"))
        unfrozen = get_param(icp, "web.base.url.freeze") != "True"
        for rec in self:
            rec.mcp_endpoint_url = base + "/mcp"
            rec.mcp_base_url_insecure = insecure
            rec.mcp_base_url_unfrozen = unfrozen

    # -- MCP Superpower membership, edited from the settings form -------

    @api.model
    def _mcp_group_field(self):
        """res.users' direct-groups field: `group_ids` on Odoo 19,
        `groups_id` on Odoo 18."""
        return ("group_ids" if "group_ids" in self.env["res.users"]._fields
                else "groups_id")

    @api.model
    def _mcp_superpower_users(self):
        group = self.env.ref("cledoo_mcp.group_superpower")
        return self.env["res.users"].sudo().search(
            [(self._mcp_group_field(), "in", group.ids)])

    @api.model
    def get_values(self):
        res = super().get_values()
        res["mcp_superpower_user_ids"] = [
            (6, 0, self._mcp_superpower_users().ids)]
        return res

    def set_values(self):
        if self.mcp_enabled and params.native_mcp_present(self.env):
            raise UserError(_(
                "Odoo's own MCP server (AI app) is installed on this "
                "database and already answers on /mcp. Cledoo MCP cannot "
                "be turned on next to it: use Odoo's server, or uninstall "
                "the \"AI MCP Server\" module first."))
        res = super().set_values()
        # A Boolean with default=True and config_parameter is stored by
        # DELETING the parameter when unchecked, and an absent parameter
        # reads back as the default (True): write the literal instead so
        # the box can actually be turned off.
        set_param(self.env["ir.config_parameter"].sudo(),
            "cledoo_mcp.annotate_messages",
            "True" if self.mcp_annotate_messages else "False")
        group = self.env.ref("cledoo_mcp.group_superpower")
        field = self._mcp_group_field()
        current = self._mcp_superpower_users()
        wanted = self.mcp_superpower_user_ids.sudo()
        (wanted - current).write({field: [(4, group.id)]})
        (current - wanted).write({field: [(3, group.id)]})
        return res
