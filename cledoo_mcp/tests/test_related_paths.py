# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""Governance decisions follow the data graph: relational field paths
and nested x2many commands reach other models, and masks/denied fields
must hold on every tool, not only on plain reads."""
import base64

from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.cledoo_mcp.lib.tools import (
    ToolAccessError, ToolInvalidParamsError)
from ..lib.params import get_param, set_param
from ..lib.auth import DEFAULT_KEY_SCOPE


@tagged("post_install", "-at_install")
class TestRelatedPaths(TransactionCase):
    def setUp(self):
        super().setUp()
        self.gw = self.env["mcp.gateway"]
        self.Policy = self.env["mcp.policy"].sudo()
        self.icp = self.env["ir.config_parameter"].sudo()
        self.ctx = {"principal": {"kind": "apikey", "uid": self.env.uid,
                                  "token_id": None, "apikey_id": None}}
        self.parent = self.env["res.partner"].create({
            "name": "Path Parent", "email": "secret@example.com",
            "phone": "+33123456789"})
        self.child = self.env["res.partner"].create({
            "name": "Path Child", "parent_id": self.parent.id})

    def _call(self, tool, args, ctx=None):
        return self.gw._execute_tool(self.env.uid, tool, args,
                                     context=ctx or self.ctx)

    def _export_text(self, fields, model="res.partner"):
        res = self._call("export_records", {
            "model": model, "fields": fields, "ids": [self.child.id],
            "inline": True})
        return base64.b64decode(res["content_base64"]).decode("utf-8-sig")

    # -- policy on models reached through a path ---------------------------

    def test_export_path_into_denied_model_refused(self):
        self.Policy.create({"name": "no users", "model_pattern": "res.users",
                            "verdict": "deny"})
        with self.assertRaises(ToolAccessError):
            self._export_text(["name", "user_id/login"])
        self.assertIn("Path Child", self._export_text(["name"]))

    def test_dotted_domain_into_denied_model_refused(self):
        self.Policy.create({"name": "no users", "model_pattern": "res.users",
                            "verdict": "deny"})
        with self.assertRaises(ToolAccessError):
            self._call("count_records", {
                "model": "res.partner",
                "domain": [["user_id.login", "=like", "a%"]]})

    def test_nested_command_into_denied_model_refused(self):
        self.Policy.create({"name": "banks hands off",
                            "model_pattern": "res.partner.bank",
                            "operation": "write", "verdict": "deny"})
        with self.assertRaises(ToolAccessError):
            self._call("update_record", {
                "model": "res.partner", "record_id": self.parent.id,
                "values": {"bank_ids": [[0, 0, {"acc_number": "X1"}]]}})

    def test_default_deny_covers_reached_models(self):
        set_param(self.icp, "cledoo_mcp.policy_default_deny", "True")
        self.Policy.create({"name": "partners ok",
                            "model_pattern": "res.partner",
                            "verdict": "allow"})
        self.assertIn("Path Child", self._export_text(["name"]))
        with self.assertRaises(ToolAccessError):
            self._export_text(["name", "user_id/login"])

    def test_model_scope_covers_reached_models(self):
        key = self.env["res.users.apikeys"].sudo()._generate(
            DEFAULT_KEY_SCOPE, "scoped", None) if False else None
        token_vals = {"scope_models": "res.partner"}
        raw = self.env["mcp.oauth.token"].sudo()._issue_pair(
            "client-x", self.env.uid, scope_vals=token_vals)
        tok = self.env["mcp.oauth.token"].sudo().search(
            [("kind", "=", "access")], order="id desc", limit=1)
        self.assertTrue(raw and key is None)
        ctx = {"principal": {"kind": "oauth", "uid": self.env.uid,
                             "token_id": tok.id, "apikey_id": None}}
        self._call("count_records", {"model": "res.partner"}, ctx=ctx)
        with self.assertRaises(ToolAccessError):
            self._call("count_records", {
                "model": "res.partner",
                "domain": [["user_id.login", "!=", False]]}, ctx=ctx)

    # -- denied fields ------------------------------------------------------

    def test_fields_deny_export_path_through_same_model(self):
        self.Policy.create({"name": "no phone", "model_pattern": "res.partner",
                            "verdict": "allow", "fields_deny": "phone"})
        with self.assertRaises(ToolAccessError):
            self._export_text(["name", "parent_id/phone"])

    def test_fields_deny_aggregates_as_object_rejected(self):
        self.Policy.create({"name": "no phone", "model_pattern": "res.partner",
                            "verdict": "allow", "fields_deny": "phone"})
        with self.assertRaises(ToolInvalidParamsError):
            self._call("aggregate_records", {
                "model": "res.partner", "groupby": ["id"],
                "aggregates": {"phone:max": 1}})

    # -- masks --------------------------------------------------------------

    def _mask_email(self):
        self.env["mcp.mask.rule"].sudo().create(
            {"model_name": "res.partner", "field_name": "email"})

    def test_mask_holds_in_export(self):
        self._mask_email()
        res = self._call("export_records", {
            "model": "res.partner", "fields": ["name", "email"],
            "ids": [self.parent.id], "inline": True})
        text = base64.b64decode(res["content_base64"]).decode("utf-8-sig")
        self.assertIn("Path Parent", text)
        self.assertNotIn("secret@example.com", text)

    def test_mask_holds_through_export_path(self):
        self._mask_email()
        with self.assertRaises(ToolAccessError):
            self._export_text(["name", "parent_id/email"])

    def test_mask_blocks_aggregate_and_domain_oracles(self):
        self._mask_email()
        with self.assertRaises(ToolAccessError):
            self._call("aggregate_records", {
                "model": "res.partner", "groupby": ["id"],
                "aggregates": ["email:max"]})
        with self.assertRaises(ToolAccessError):
            self._call("count_records", {
                "model": "res.partner",
                "domain": [["email", "=like", "s%"]]})

    def test_mask_reached_from_another_model(self):
        self._mask_email()
        with self.assertRaises(ToolAccessError):
            self._call("count_records", {
                "model": "res.users",
                "domain": [["partner_id.email", "=like", "s%"]]})

    def test_plain_read_still_masked_not_denied(self):
        self._mask_email()
        res = self._call("get_record", {
            "model": "res.partner", "record_id": self.parent.id,
            "fields": ["name", "email"]})
        self.assertNotIn("secret@example.com", str(res))
        self.assertIn("Path Parent", str(res))

    # -- the connection cannot dismantle its own governance ----------------

    def test_mcp_models_not_writable_in_any_mode(self):
        self.assertFalse(get_param(self.icp, "cledoo_mcp.guard_mode"))
        rule = self.Policy.create({"name": "r", "model_pattern": "x.y",
                                   "verdict": "deny"})
        with self.assertRaises(ToolAccessError):
            self._call("update_record", {
                "model": "mcp.policy", "record_id": rule.id,
                "values": {"active": False}})
        row = self.env["mcp.audit.log"].sudo().create({
            "principal_key": "apikey:1", "tool": "t", "outcome": "ok"})
        with self.assertRaises(ToolAccessError):
            self._call("delete_record", {
                "model": "mcp.audit.log", "record_id": row.id})
        self.assertTrue(rule.active and row.exists())

    def test_own_parameters_not_writable_in_full_mode(self):
        set_param(self.icp, "cledoo_mcp.readonly", "False")
        param = self.icp.search([("key", "=", "cledoo_mcp.readonly")])
        with self.assertRaises(ToolAccessError):
            self._call("update_record", {
                "model": "ir.config_parameter", "record_id": param.id,
                "values": {"value": "x"}})
        with self.assertRaises(ToolAccessError):
            self._call("create_record", {
                "model": "ir.config_parameter",
                "values": {"key": "cledoo_mcp.guard_mode", "value": "full"}})
        res = self._call("create_record", {
            "model": "ir.config_parameter",
            "values": {"key": "other.module.flag", "value": "1"}})
        self.assertTrue(res["id"])

    def test_guarded_nested_command_cannot_grant_superpower(self):
        set_param(self.icp, "cledoo_mcp.guard_mode", "superpower")
        gf = ("group_ids" if "group_ids" in self.env["res.users"]._fields
              else "groups_id")
        user = self.env["res.users"].create({
            "name": "Nested", "login": "nested@test",
            gf: [(6, 0, [self.env.ref("base.group_user").id,
                         self.env.ref("base.group_system").id])]})
        group = self.env.ref("cledoo_mcp.group_superpower")
        ctx = {"principal": {"kind": "apikey", "uid": user.id,
                             "token_id": None, "apikey_id": None}}
        with self.assertRaises(ToolAccessError):
            self.gw._execute_tool(user.id, "update_record", {
                "model": "res.partner", "record_id": user.partner_id.id,
                "values": {"user_ids": [[1, user.id,
                                         {gf: [[4, group.id]]}]]}},
                context=ctx)
        self.assertTrue(self.gw._guardrails_apply(user.id))

    # -- stable OAuth principal --------------------------------------------

    def test_principal_key_survives_token_rotation(self):
        Token = self.env["mcp.oauth.token"].sudo()
        Token._issue_pair("client-y", self.env.uid)
        first = Token.search([("kind", "=", "access")], order="id desc",
                             limit=1)
        Token._issue_pair("client-y", self.env.uid, pair_id=first.pair_id)
        second = Token.search([("kind", "=", "access")], order="id desc",
                              limit=1)
        self.assertNotEqual(first.id, second.id)
        keys = []
        for tok in (first, second):
            ctx = {"principal": {"kind": "oauth", "uid": self.env.uid,
                                 "token_id": tok.id, "apikey_id": None}}
            self._call("count_records", {"model": "res.partner"}, ctx=ctx)
            keys.append(self.env["mcp.audit.log"].sudo().search(
                [], order="id desc", limit=1).principal_key)
        self.assertEqual(keys[0], keys[1])
        self.assertTrue(keys[0].startswith("token:"))
        self.env["mcp.principal.suspension"].sudo().create(
            {"principal_key": keys[0], "reason": "test"})
        ctx = {"principal": {"kind": "oauth", "uid": self.env.uid,
                             "token_id": second.id, "apikey_id": None}}
        with self.assertRaises(ToolAccessError):
            self._call("count_records", {"model": "res.partner"}, ctx=ctx)

    # -- analytics is for administrators -----------------------------------

    def test_analytics_refused_to_non_admin(self):
        gf = ("group_ids" if "group_ids" in self.env["res.users"]._fields
              else "groups_id")
        user = self.env["res.users"].create({
            "name": "Plain", "login": "plain-analytics@test",
            gf: [(6, 0, [self.env.ref("base.group_user").id])]})
        ctx = {"principal": {"kind": "apikey", "uid": user.id,
                             "token_id": None, "apikey_id": None}}
        with self.assertRaises(ToolAccessError):
            self.gw._execute_tool(user.id, "mcp_analytics", {}, context=ctx)
