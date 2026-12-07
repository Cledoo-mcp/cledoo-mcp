# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""The global read-only kill-switch (system parameter
`cledoo_mcp.readonly`): write tools refused in the pipeline, plus a
filtered tools/list."""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.cledoo_mcp.lib.tools import ToolAccessError
from ..lib.params import get_param, set_param


@tagged("post_install", "-at_install")
class TestReadonlyMode(TransactionCase):
    def setUp(self):
        super().setUp()
        self.icp = self.env["ir.config_parameter"].sudo()
        self.gw = self.env["mcp.gateway"]

    def set_ro(self, value):
        set_param(self.icp, "cledoo_mcp.readonly", "True" if value else "False")

    def test_write_tool_blocked_when_on(self):
        self.set_ro(True)
        with self.assertRaises(ToolAccessError) as ctx:
            self.gw._execute_tool(self.env.uid, "create_record",
                                  {"model": "res.partner",
                                   "values": {"name": "RO Co"}})
        self.assertIn("read-only", ctx.exception.message)

    def test_read_tool_allowed_when_on(self):
        self.set_ro(True)
        res = self.gw._execute_tool(self.env.uid, "count_records",
                                    {"model": "res.partner"})
        self.assertGreaterEqual(res["count"], 0)

    def test_write_tool_allowed_when_off(self):
        self.set_ro(False)
        res = self.gw._execute_tool(self.env.uid, "create_record",
                                    {"model": "res.partner",
                                     "values": {"name": "RW Co"}})
        self.assertTrue(res["id"])

    def test_default_is_off(self):
        set_param(self.icp, "cledoo_mcp.readonly", False)
        res = self.gw._execute_tool(self.env.uid, "create_record",
                                    {"model": "res.partner",
                                     "values": {"name": "Default Co"}})
        self.assertTrue(res["id"])

    def test_tools_list_filtered_when_on(self):
        self.set_ro(True)
        tools = {t["name"]: t for t in self.gw._list_tools(self.env.uid)}
        names = set(tools)
        self.assertNotIn("create_record", names)
        self.assertNotIn("delete_record", names)
        self.assertIn("search_records", names)
        # Read-only governance tools stay visible.
        self.assertIn("mcp_analytics", names)
        self.set_ro(False)
        names = {t["name"] for t in self.gw._list_tools(self.env.uid)}
        self.assertIn("create_record", names)

    def test_settings_field_roundtrip(self):
        s = self.env["res.config.settings"].create({"mcp_readonly": True})
        s.execute()
        self.assertEqual(get_param(self.icp, "cledoo_mcp.readonly"), "True")

