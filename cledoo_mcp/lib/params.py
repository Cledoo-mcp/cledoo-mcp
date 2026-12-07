# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""System-parameter helpers shared by the MCP controllers."""

# The Settings toggle writes the literal "True", but integrators routinely
# set ir.config_parameter by hand ("true", "1", "yes"); treat every common
# truthy spelling as enabled instead of failing closed on a case mismatch.
_TRUTHY = ("true", "1", "yes", "on")


def get_param(icp, key, default=False):
    """Raw (string) value of a system parameter. ``icp`` is the
    ir.config_parameter recordset, sudo'ed or not by the caller. Odoo 20
    replaced get_param/set_param with typed accessors (get_str, ...)."""
    if hasattr(icp, "get_param"):
        return icp.get_param(key, default)
    return icp.get_str(key, default)


def set_param(icp, key, value):
    if hasattr(icp, "set_param"):
        return icp.set_param(key, value)
    return icp.set_str(key, value)


# Odoo 20 Enterprise ships its own MCP server on the same /mcp route, in
# this module (auto-installed with the AI app). The two cannot share the
# address: when it is there, Cledoo MCP stays off and says why.
NATIVE_MCP_MODULE = "ai_mcp"


def native_mcp_present(env):
    return NATIVE_MCP_MODULE in env.registry._init_modules


def is_enabled(env):
    if native_mcp_present(env):
        return False
    val = get_param(env["ir.config_parameter"].sudo(), "cledoo_mcp.enabled")
    return str(val or "").strip().lower() in _TRUTHY


def get_int_param(env, key, default):
    """An ir.config_parameter as int, falling back on absent/garbage values."""
    val = get_param(env["ir.config_parameter"].sudo(), key)
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return default
