# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""Binary field values across Odoo versions.

Up to Odoo 19 a Binary field holds base64 (``ir.attachment.raw`` holds
bytes) and ``read()`` returns that base64. Odoo 20 holds a ``BinaryValue``
object everywhere, refuses plain bytes on write, and ``read()`` returns
``{"content": <base64>, "size": <bytes>, ...}``.
"""
import base64

try:
    from odoo.tools.binary import BinaryBytes, BinaryValue  # Odoo 20+
except ImportError:
    BinaryBytes = BinaryValue = None


def read_size(value):
    """Size in bytes of a binary value as returned by ``read()``."""
    if isinstance(value, dict):
        return value.get("size") or len(value.get("content") or "") * 3 // 4
    return len(value) * 3 // 4


def read_bytes(value):
    """Content of a binary value as returned by ``read()``."""
    if isinstance(value, dict):
        value = value.get("content") or ""
    return base64.b64decode(value)


def raw_bytes(value):
    """Content of ``ir.attachment.raw`` read as a record attribute."""
    if not value:
        return b""
    if BinaryValue is not None and isinstance(value, BinaryValue):
        return value.content
    return bytes(value)


def field_bytes(value):
    """Content of a Binary field read as a record attribute."""
    if not value:
        return b""
    if BinaryValue is not None and isinstance(value, BinaryValue):
        return value.content
    return base64.b64decode(value)


def to_field(raw, filename=""):
    """Value to write into a Binary field from bytes."""
    if BinaryBytes is not None:
        return BinaryBytes(raw, filename=filename)
    return base64.b64encode(raw)
