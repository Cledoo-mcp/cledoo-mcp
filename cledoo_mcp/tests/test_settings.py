# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from ..lib.params import get_param, set_param



@tagged("post_install", "-at_install")
class TestMcpSettings(TransactionCase):
    def test_toggle_roundtrip_via_config_parameter(self):
        S = self.env["res.config.settings"]
        s = S.create({"mcp_enabled": True})
        s.execute()
        self.assertEqual(get_param(self.env["ir.config_parameter"].sudo(),
            "cledoo_mcp.enabled"), "True")
        s2 = S.create({"mcp_enabled": False})
        s2.execute()
        self.assertNotEqual(get_param(self.env["ir.config_parameter"].sudo(),
            "cledoo_mcp.enabled"), "True")

    def test_default_is_disabled(self):
        # fresh install: param absent or not "True"
        self.env["ir.config_parameter"].sudo().search(
            [("key", "=", "cledoo_mcp.enabled")]).unlink()
        self.assertNotEqual(get_param(self.env["ir.config_parameter"].sudo(),
            "cledoo_mcp.enabled"), "True")

    def test_endpoint_url_computed(self):
        s = self.env["res.config.settings"].create({})
        self.assertTrue(s.mcp_endpoint_url.endswith("/mcp"))

    def test_base_url_warnings_computed(self):
        icp = self.env["ir.config_parameter"].sudo()
        set_param(icp, "web.base.url", "http://erp.internal.lan")
        set_param(icp, "web.base.url.freeze", "False")
        s = self.env["res.config.settings"].create({})
        self.assertTrue(s.mcp_base_url_insecure)
        self.assertTrue(s.mcp_base_url_unfrozen)
        set_param(icp, "web.base.url", "https://erp.example.com")
        set_param(icp, "web.base.url.freeze", "True")
        s2 = self.env["res.config.settings"].create({})
        self.assertFalse(s2.mcp_base_url_insecure)
        self.assertFalse(s2.mcp_base_url_unfrozen)

    def test_localhost_http_not_flagged(self):
        # dev instances on http://localhost must not see the warning
        set_param(self.env["ir.config_parameter"].sudo(),
            "web.base.url", "http://localhost:8069")
        s = self.env["res.config.settings"].create({})
        self.assertFalse(s.mcp_base_url_insecure)

@tagged("post_install", "-at_install")
class TestModuleVersionInSettings(TransactionCase):
    def test_settings_expose_running_module_version(self):
        # the Settings page must show which code is deployed; the manifest
        # is the truth for the running code (a stale DB version after a
        # code sync without -u would lie)
        from odoo.modules.module import get_manifest
        s = self.env["res.config.settings"].create({})
        self.assertEqual(s.mcp_module_version,
                         get_manifest("cledoo_mcp")["version"])
        self.assertTrue(s.mcp_module_version)

    def test_version_field_is_in_the_settings_view(self):
        arch = self.env.ref(
            "cledoo_mcp.res_config_settings_view_form_mcp").arch_db
        self.assertIn("mcp_module_version", arch)


@tagged("post_install", "-at_install")
class TestAnnotateToggle(TransactionCase):
    def test_chatter_badge_can_be_turned_off(self):
        s = self.env["res.config.settings"].create(
            {"mcp_annotate_messages": False})
        s.execute()
        self.assertEqual(get_param(self.env["ir.config_parameter"].sudo(),
            "cledoo_mcp.annotate_messages"), "False")
        again = self.env["res.config.settings"].create({})
        self.assertFalse(again.mcp_annotate_messages)
