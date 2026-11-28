# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""Outbound guardrail: under guardrails, an AI connection cannot reach
anyone outside on its own — no chatter post to partners or followers, no
composer send, no direct or scheduled mail. Internal notes stay allowed.

Trust boundary: the `cledoo_mcp_agent` context key is stamped by the
governance pipeline (models/governance.py, the trusted layer) and only
for calls the guardrails bind — never in "full" mode, never for an MCP
Superpower user in "superpower" mode. Human UI sessions never carry it.
The checks live at ORM level so every path a tool can take to mail is
covered: base create_record on mail.mail, mail.template.send_mail,
activity "send email" actions, and indirect business flows whose
automations email externally as a side effect of a record write.

A blocked message is sent by a person in Odoo, or by a connection the
guardrails do not bind.

Not covered: SMS (sms.sms / sms.composer), and applications that queue
their own sends for a later cron (a mass mailing set to "in queue", a
marketing automation). Deny writes on those models with a policy rule
if they are installed."""
from odoo import api, models
from odoo.exceptions import UserError


def _agent_key(env):
    """The stamped principal of a guarded AI call, or None."""
    return env.context.get("cledoo_mcp_agent") or None


_BLOCKED = ("AGENT_OUTBOUND_BLOCKED: guardrails are on, so an AI "
            "connection cannot %s. A person can do it in Odoo; the AI "
            "can leave an internal note instead.")


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def message_post(self, **kwargs):
        if _agent_key(self.env):
            if self._outbound_guarded(kwargs):
                raise UserError(_BLOCKED % "send a message to partners "
                                           "or followers")
            # Internal note: strip the agent stamp so the notification
            # pipeline's own mail.mail creation (email-notified internal
            # followers) doesn't trip the mail.mail guard below. Internal
            # notes never reach external partners, so stripping is safe.
            return super(MailThread, self.with_context(
                cledoo_mcp_agent=False)).message_post(**kwargs)
        return super().message_post(**kwargs)

    def _outbound_guarded(self, kwargs):
        """Recipient-first predicate: explicit partner_ids => always
        guarded; else a non-internal resolved subtype (comment reaching
        followers) => guarded; internal notes pass."""
        if kwargs.get("partner_ids"):
            return True
        subtype_xmlid = kwargs.get("subtype_xmlid")
        if subtype_xmlid and subtype_xmlid != "mail.mt_note":
            subtype = self.env.ref(subtype_xmlid, raise_if_not_found=False)
            if subtype is not None and not subtype.internal:
                return True
        subtype_id = kwargs.get("subtype_id")
        if subtype_id:
            subtype = self.env["mail.message.subtype"].browse(subtype_id)
            if subtype.exists() and not subtype.internal:
                return True
        return False

    def message_notify(self, **kwargs):
        if _agent_key(self.env) and kwargs.get("partner_ids"):
            raise UserError(_BLOCKED % "notify partners")
        return super().message_notify(**kwargs)


class MailComposeMessage(models.TransientModel):
    _inherit = "mail.compose.message"

    def action_send_mail(self):
        if _agent_key(self.env):
            raise UserError(_BLOCKED % "send from the mail composer")
        return super().action_send_mail()


class MailScheduledMessage(models.Model):
    _inherit = "mail.scheduled.message"

    @api.model_create_multi
    def create(self, vals_list):
        if _agent_key(self.env):
            # The deferred cron send runs context-free, so nothing could
            # check it later. Covers the composer's schedule action and
            # copy() too.
            raise UserError(_BLOCKED % "schedule messages for later "
                                       "delivery")
        return super().create(vals_list)

    def write(self, vals):
        if _agent_key(self.env):
            raise UserError(_BLOCKED % "modify scheduled messages")
        return super().write(vals)
    # unlink() deliberately open: cancelling a scheduled send is not
    # outbound communication.


class MailMail(models.Model):
    _inherit = "mail.mail"

    @api.model_create_multi
    def create(self, vals_list):
        """Creating a mail.mail record directly (or via a template send,
        which funnels into mail.mail.sudo().create()) skips
        message_post's guard entirely and the queue cron flushes it
        unguarded — so it is blocked here."""
        if _agent_key(self.env):
            raise UserError(_BLOCKED % "create outgoing mail")
        return super().create(vals_list)

    def write(self, vals):
        """Same rationale as create: the queue cron flushes unguarded,
        so an AI rewriting email_to/body_html/state on a queued or
        exception row would make the cron send its content."""
        if _agent_key(self.env):
            raise UserError(_BLOCKED % "modify queued outgoing mail")
        return super().write(vals)
