# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""AI access mode (Settings > MCP Server): full / guarded / superpower.
Guardrails = no outbound communication, no change to security settings
or automations, no write matched by a guard-verdict policy rule."""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.cledoo_mcp.lib.tools import ToolAccessError, ToolError
from ..lib.params import get_param, set_param


@tagged("post_install", "-at_install")
class TestGuardrails(TransactionCase):
    def setUp(self):
        super().setUp()
        self.gw = self.env["mcp.gateway"]
        self.icp = self.env["ir.config_parameter"].sudo()
        self.gf = ("group_ids" if "group_ids" in self.env["res.users"]._fields
                   else "groups_id")
        self.group = self.env.ref("cledoo_mcp.group_superpower")
        admin_groups = [self.env.ref("base.group_user").id,
                        self.env.ref("base.group_system").id,
                        self.env.ref("base.group_partner_manager").id]
        self.plain = self.env["res.users"].create({
            "name": "Plain", "login": "guard-plain@test",
            "email": "guard-plain@example.com",
            self.gf: [(6, 0, admin_groups)]})
        self.power = self.env["res.users"].create({
            "name": "Power", "login": "guard-power@test",
            "email": "guard-power@example.com",
            self.gf: [(6, 0, admin_groups + [self.group.id])]})
        self.partner = self.env["res.partner"].create(
            {"name": "Guarded Co", "email": "g@example.com"})

    def _mode(self, mode):
        set_param(self.icp, "cledoo_mcp.guard_mode", mode)

    def _ctx(self, user):
        return {"principal": {"kind": "apikey", "uid": user.id,
                              "token_id": None, "apikey_id": None}}

    def _call(self, user, tool, args):
        return self.gw._execute_tool(user.id, tool, args,
                                     context=self._ctx(user))

    def _delete(self, user):
        victim = self.env["res.partner"].create({"name": "Victim"})
        return self._call(user, "delete_record",
                          {"model": "res.partner", "record_id": victim.id})

    def _post_to_followers(self, user):
        return self._call(user, "post_message", {
            "model": "res.partner", "record_id": self.partner.id,
            "body": "hello", "subtype": "mail.mt_comment"})

    # -- mode resolution ----------------------------------------------------

    def test_default_mode_is_full(self):
        self.assertFalse(get_param(self.icp, "cledoo_mcp.guard_mode"))
        self.assertFalse(self.gw._guardrails_apply(self.plain.id))

    def test_mode_matrix(self):
        for mode, plain, power in (("full", False, False),
                                   ("guarded", True, True),
                                   ("superpower", True, False)):
            self._mode(mode)
            self.assertEqual(self.gw._guardrails_apply(self.plain.id), plain,
                             mode)
            self.assertEqual(self.gw._guardrails_apply(self.power.id), power,
                             mode)

    def test_unknown_mode_fails_closed(self):
        self._mode("whatever")
        self.assertTrue(self.gw._guardrails_apply(self.power.id))

    # -- guard-verdict policy rules ----------------------------------------

    def test_shipped_delete_guardrail_inert_in_full_mode(self):
        self._mode("full")
        self.assertTrue(self._delete(self.plain))

    def test_delete_blocked_under_guardrails(self):
        self._mode("guarded")
        with self.assertRaises(ToolAccessError) as ctx:
            self._delete(self.plain)
        self.assertIn("guardrail", str(ctx.exception))
        with self.assertRaises(ToolAccessError):
            self._delete(self.power)   # "guarded" spares nobody

    def test_superpower_user_works_without_guardrails(self):
        self._mode("superpower")
        self.assertTrue(self._delete(self.power))
        with self.assertRaises(ToolAccessError):
            self._delete(self.plain)

    def test_guard_rule_never_blocks_reads(self):
        self._mode("guarded")
        self.env["mcp.policy"].sudo().create({
            "name": "partners hands off", "model_pattern": "res.partner",
            "operation": "any", "verdict": "guard", "sequence": 1})
        res = self._call(self.plain, "count_records",
                         {"model": "res.partner"})
        self.assertGreaterEqual(res["count"], 1)
        with self.assertRaises(ToolAccessError):
            self._call(self.plain, "update_record", {
                "model": "res.partner", "record_id": self.partner.id,
                "values": {"name": "Renamed"}})

    def test_skipped_guard_rule_lets_later_deny_decide(self):
        """A guard rule is transparent for calls it does not bind: the
        next matching rule still decides (here a deny)."""
        self._mode("full")
        Policy = self.env["mcp.policy"].sudo()
        Policy.create({"name": "g", "model_pattern": "res.partner",
                       "operation": "write", "verdict": "guard",
                       "sequence": 1})
        Policy.create({"name": "d", "model_pattern": "res.partner",
                       "operation": "write", "verdict": "deny",
                       "sequence": 2})
        with self.assertRaises(ToolAccessError) as ctx:
            self._call(self.plain, "update_record", {
                "model": "res.partner", "record_id": self.partner.id,
                "values": {"name": "Renamed"}})
        self.assertIn('policy rule "d"', str(ctx.exception))

    def test_guard_denial_is_audited_with_rule(self):
        self._mode("guarded")
        # Plain try/except: TransactionCase.assertRaises rolls its own
        # savepoint back, which would discard the audit row under test.
        try:
            self._delete(self.plain)
            self.fail("expected ToolAccessError")
        except ToolAccessError:
            pass
        row = self.env["mcp.audit.log"].sudo().search(
            [("user_id", "=", self.plain.id)], order="id desc", limit=1)
        self.assertEqual(row.outcome, "denied")
        self.assertEqual(
            row.policy_rule_id,
            self.env.ref("cledoo_mcp.policy_guard_delete"))

    # -- protected models ---------------------------------------------------

    def test_cannot_switch_guardrails_off(self):
        self._mode("guarded")
        with self.assertRaises(ToolAccessError):
            self._call(self.plain, "create_record", {
                "model": "ir.config_parameter",
                "values": {"key": "cledoo_mcp.guard_mode",
                           "value": "full"}})
        param = self.icp.search([("key", "=", "cledoo_mcp.guard_mode")])
        with self.assertRaises(ToolAccessError):
            self._call(self.plain, "update_record", {
                "model": "ir.config_parameter", "record_id": param.id,
                "values": {"value": "full"}})
        self.assertEqual(get_param(self.icp, "cledoo_mcp.guard_mode"),
                         "guarded")

    def test_cannot_self_grant_superpower(self):
        self._mode("superpower")
        with self.assertRaises(ToolAccessError):
            self._call(self.plain, "update_record", {
                "model": "res.users", "record_id": self.plain.id,
                "values": {self.gf: [(4, self.group.id)]}})
        with self.assertRaises(ToolAccessError):
            self._call(self.plain, "update_record", {
                "model": "res.groups", "record_id": self.group.id,
                "values": {"name": "x"}})
        self.assertTrue(self.gw._guardrails_apply(self.plain.id))

    def test_cannot_edit_mcp_rules_or_automations(self):
        self._mode("guarded")
        rule = self.env.ref("cledoo_mcp.policy_guard_delete")
        for model, rec_id, values in (
                ("mcp.policy", rule.id, {"active": False}),
                ("ir.cron", self.env.ref(
                    "cledoo_mcp.ir_cron_behavior_scan").id,
                 {"active": False})):
            with self.assertRaises(ToolAccessError):
                self._call(self.plain, "update_record", {
                    "model": model, "record_id": rec_id, "values": values})
        self.assertTrue(rule.active)

    def test_protected_models_stay_readable(self):
        self._mode("guarded")
        res = self._call(self.plain, "count_records", {"model": "mcp.policy"})
        self.assertGreaterEqual(res["count"], 1)

    def test_other_user_fields_still_writable(self):
        self._mode("guarded")
        self._call(self.plain, "update_record", {
            "model": "res.users", "record_id": self.plain.id,
            "values": {"name": "Plain Renamed"}})
        self.assertEqual(self.plain.name, "Plain Renamed")

    def test_full_mode_leaves_other_protected_models_to_odoo_acls(self):
        """Full mode: only the MCP models and parameters stay off limits;
        the rest is the connected user's Odoo rights."""
        self._mode("full")
        cron = self.env.ref("cledoo_mcp.ir_cron_mcp_session_gc")
        self._call(self.plain, "update_record", {
            "model": "ir.cron", "record_id": cron.id,
            "values": {"name": "renamed by an admin connection"}})
        self.assertEqual(cron.name, "renamed by an admin connection")

    # -- outbound, end to end through the pipeline -------------------------

    def test_outbound_blocked_under_guardrails(self):
        self._mode("guarded")
        with self.assertRaises(ToolError) as ctx:
            self._post_to_followers(self.plain)
        self.assertIn("AGENT_OUTBOUND_BLOCKED", str(ctx.exception))

    def test_internal_note_allowed_under_guardrails(self):
        self._mode("guarded")
        res = self._call(self.plain, "post_message", {
            "model": "res.partner", "record_id": self.partner.id,
            "body": "internal note"})
        self.assertTrue(res)

    def test_outbound_open_in_full_mode_and_for_superpower(self):
        self._mode("full")
        self.assertTrue(self._post_to_followers(self.plain))
        self._mode("superpower")
        self.assertTrue(self._post_to_followers(self.power))
        with self.assertRaises(ToolError):
            self._post_to_followers(self.plain)

    # -- settings -----------------------------------------------------------

    def test_settings_roundtrip_mode_and_members(self):
        s = self.env["res.config.settings"].create({
            "mcp_guard_mode": "superpower",
            "mcp_superpower_user_ids": [(6, 0, [self.plain.id])]})
        s.execute()
        self.assertEqual(get_param(self.icp, "cledoo_mcp.guard_mode"),
                         "superpower")
        self.assertFalse(self.gw._guardrails_apply(self.plain.id))
        self.assertTrue(self.gw._guardrails_apply(self.power.id))
        values = self.env["res.config.settings"].get_values()
        self.assertEqual(values["mcp_superpower_user_ids"],
                         [(6, 0, [self.plain.id])])

    def test_settings_default_mode_shown_as_full(self):
        s = self.env["res.config.settings"].create({})
        self.assertEqual(s.mcp_guard_mode, "full")
