# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
{
    "name": "Cledoo: Odoo MCP Server - Claude, GPT, Copilot",
    # The source tree is the same on every series (18, 19, 20); a hard
    # series prefix makes the other series refuse to install, so each
    # release branch carries its own (18.0.2.0.0 on branch 18.0, ...).
    # Branch 20.0 also differs by its access-rights file (ir.access.csv)
    # and by "excludes".
    "version": "20.0.2.0.0",
    "summary": "MCP Server for Odoo: connect Claude, ChatGPT, Copilot and any "
               "AI agent. Free and open source, secured by your own Odoo "
               "permissions, with guardrails, audit trail and policies.",
    "description": """
Give Claude direct access to your Odoo -- free, open source, and secured by
your own permissions.

Cledoo MCP turns your Odoo instance into a native MCP server. Install the
module, flip one switch in Settings, and Claude (claude.ai, Claude Desktop)
or any MCP client connects directly to /mcp -- with a standard Odoo API key,
or the built-in OAuth 2.1 flow with a consent screen (paste the URL,
approve, done). No external server, no new dependency, nothing leaving your
instance.

Every tool runs as the connected user, under their existing Odoo ACLs,
record rules and field rights -- exactly what they can do in the UI.
Token-efficient by design: a curated model catalog, compact metadata and
response guards so the AI spends its context on answers, not noise. Multi-
company aware, tested on Odoo 18, 19 and 20 (Community).

Govern the AI itself, all included: an AI access mode (full access,
guardrails, or guardrails for everyone but a few trusted users), a global
read-only switch, per-connection scopes, an exportable audit trail of every
AI call, data privacy masking, allow/deny policies with a dry-run
simulator, daily quotas and behavior alerts.

Data privacy: the module collects no data and contacts no external
service.

Not installable on Odoo Online (SaaS): custom modules require Odoo.sh or an
on-premise deployment.
""",
    "category": "AI",
    "author": "Cledoo",
    "maintainer": "Cledoo",
    # Shown on the Apps Store page and in Apps inside each instance; the UTM
    # lets cledoo.com count visits that come from the module.
    "website": "https://cledoo.com/?utm_source=odoo_module&utm_medium=manifest",
    "license": "LGPL-3",
    "price": 0.0,
    "currency": "EUR",
    "images": [
        "static/description/banner.gif",
        "static/description/banner.png",
        "static/description/screenshot_1_settings.png",
        "static/description/screenshot_2_connect_claude.png",
        "static/description/screenshot_5_oauth_consent.png",
        "static/description/screenshot_6_chatter_badge.png",
    ],
    "depends": ["base", "web", "base_setup", "mail"],
    # Odoo 20 Enterprise: its own MCP server answers on the same /mcp route.
    "excludes": ["ai_mcp"],
    "data": [
        "security/security.xml",
        "security/ir.access.csv",
        "data/mcp_model_profiles.xml",
        "data/mcp_data.xml",
        "data/governance_data.xml",
        "views/oauth_admin_views.xml",
        "views/mcp_session_views.xml",
        "views/model_profile_views.xml",
        "views/audit_views.xml",
        "views/apikey_views.xml",
        "views/policy_views.xml",
        "views/policy_simulate_views.xml",
        "views/mask_views.xml",
        "views/quota_views.xml",
        "views/behavior_views.xml",
        # After the action-defining view files above: the settings form
        # and the menu reference their act_window xmlids, which must exist
        # on a fresh install.
        "views/res_config_settings_views.xml",
        "views/oauth_templates.xml",
        "views/oauth_consent_templates.xml",
        "views/menu.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "cledoo_mcp/static/src/core/message_model_patch.js",
            "cledoo_mcp/static/src/core/message_patch.xml",
        ],
    },
    "application": True,
    "installable": True,
}
