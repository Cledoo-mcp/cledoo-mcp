# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""Odoo 20 Enterprise has its own MCP server on /mcp (module ai_mcp).
When it is installed, Cledoo MCP must stay off and say so."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from ..lib import params
from ..lib.params import set_param

NATIVE = "odoo.addons.cledoo_mcp.lib.params.native_mcp_present"


@tagged("post_install", "-at_install")
class TestNativeGuard(TransactionCase):
    def setUp(self):
        super().setUp()
        set_param(self.env["ir.config_parameter"].sudo(),
                  "cledoo_mcp.enabled", "True")

    def test_absent_on_this_database(self):
        # The test databases are Community: no native server.
        self.assertFalse(params.native_mcp_present(self.env))
        self.assertTrue(params.is_enabled(self.env))

    def test_native_server_turns_the_endpoint_off(self):
        with patch(NATIVE, return_value=True):
            self.assertFalse(params.is_enabled(self.env))

    def test_settings_refuse_to_enable_next_to_native(self):
        settings = self.env["res.config.settings"].create(
            {"mcp_enabled": True})
        with patch(NATIVE, return_value=True), self.assertRaises(UserError):
            settings.execute()

    def test_settings_can_still_disable_next_to_native(self):
        settings = self.env["res.config.settings"].create(
            {"mcp_enabled": False})
        with patch(NATIVE, return_value=True):
            settings.execute()
