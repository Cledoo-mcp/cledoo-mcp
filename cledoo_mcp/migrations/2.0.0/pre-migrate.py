# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""1.x -> 2.0.0: the opt-in anonymous usage ping is gone (model, cron and
parameters). The cron is a noupdate record, so the module update would
not remove it by itself and it would keep pointing at a model that no
longer exists — drop it here, before the registry loads."""


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'cledoo_mcp' AND name = 'ir_cron_mcp_telemetry' "
        "AND model = 'ir.cron'")
    row = cr.fetchone()
    if row:
        cr.execute("SELECT ir_actions_server_id FROM ir_cron WHERE id = %s",
                   row)
        action = cr.fetchone()
        cr.execute("DELETE FROM ir_cron WHERE id = %s", row)
        if action:
            cr.execute("DELETE FROM ir_act_server WHERE id = %s", action)
    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'cledoo_mcp' AND name = 'ir_cron_mcp_telemetry'")
    cr.execute(
        "DELETE FROM ir_config_parameter WHERE key IN "
        "('cledoo_mcp.telemetry', 'cledoo_mcp.telemetry_first_seen', "
        "'cledoo_mcp.telemetry_url')")
