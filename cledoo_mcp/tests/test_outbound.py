# SPDX-License-Identifier: LGPL-3.0-or-later
# Copyright (c) 2026 Cledoo
"""Outbound guardrail at ORM level: every path to mail is blocked for a
call stamped with `cledoo_mcp_agent` (the pipeline stamps it only when
the guardrails bind the call); humans are never affected."""
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestOutboundGuard(TransactionCase):
    def setUp(self):
        super().setUp()
        self.partner = self.env["res.partner"].create(
            {"name": "Recipient", "email": "r@example.com"})
        self.agent_env = self.env(context=dict(
            self.env.context, cledoo_mcp_agent="apikey:1"))
        self.gf = ("group_ids" if "group_ids" in self.env["res.users"]._fields
                   else "groups_id")

    def _agent_partner(self):
        return self.agent_env["res.partner"].browse(self.partner.id)

    def test_agent_post_to_partners_blocked(self):
        with self.assertRaises(UserError) as ctx:
            self._agent_partner().message_post(
                body="hi", partner_ids=[self.partner.id])
        self.assertIn("AGENT_OUTBOUND_BLOCKED", str(ctx.exception))

    def test_agent_comment_to_followers_blocked(self):
        with self.assertRaises(UserError):
            self._agent_partner().message_post(
                body="hi", subtype_xmlid="mail.mt_comment")

    def test_agent_notify_blocked(self):
        with self.assertRaises(UserError):
            self._agent_partner().message_notify(
                body="hi", partner_ids=[self.partner.id])

    def test_internal_note_not_guarded(self):
        msg = self._agent_partner().message_post(body="internal note")
        self.assertTrue(msg.id)

    def test_human_never_guarded(self):
        msg = self.partner.message_post(
            body="human", partner_ids=[self.partner.id])
        self.assertTrue(msg.id)

    def test_scheduling_blocked_for_agent(self):
        if "mail.scheduled.message" not in self.env:
            self.skipTest("mail.scheduled.message not available")
        with self.assertRaises(UserError):
            self.agent_env["mail.scheduled.message"].create({
                "model": "res.partner", "res_id": self.partner.id,
                "body": "later", "author_id": self.env.user.partner_id.id,
                "scheduled_date": "2099-01-01 00:00:00"})

    def test_agent_mail_mail_create_blocked(self):
        with self.assertRaises(UserError):
            self.agent_env["mail.mail"].create({
                "subject": "x", "email_to": "x@example.com",
                "body_html": "<p>x</p>"})

    def test_human_mail_mail_create_fine(self):
        mail = self.env["mail.mail"].create({
            "subject": "x", "email_to": "x@example.com",
            "body_html": "<p>x</p>"})
        self.assertTrue(mail.id)

    def test_agent_mail_mail_write_blocked(self):
        mail = self.env["mail.mail"].create({
            "subject": "x", "email_to": "x@example.com",
            "body_html": "<p>x</p>"})
        with self.assertRaises(UserError):
            self.agent_env["mail.mail"].browse(mail.id).write(
                {"email_to": "attacker@example.com"})

    def test_agent_template_send_mail_blocked(self):
        template = self.env["mail.template"].create({
            "name": "T", "model_id": self.env["ir.model"]._get_id(
                "res.partner"),
            "subject": "s", "body_html": "<p>b</p>",
            "email_to": "x@example.com"})
        with self.assertRaises(UserError):
            template.with_context(cledoo_mcp_agent="apikey:1").send_mail(
                self.partner.id, force_send=False)

    def test_agent_composer_send_blocked(self):
        composer = self.agent_env["mail.compose.message"].create({
            "model": "res.partner", "res_ids": [self.partner.id],
            "body": "<p>x</p>", "subject": "s",
            "partner_ids": [(6, 0, [self.partner.id])]})
        with self.assertRaises(UserError):
            composer.action_send_mail()

    def test_agent_internal_note_with_email_follower_succeeds(self):
        """An internal note must not trip the mail.mail create guard
        when a follower is notified by email — the notification pipeline
        creates mail.mail rows INSIDE message_post, which therefore runs
        with the agent stamp stripped."""
        follower = self.env["res.users"].create({
            "name": "Note Follower", "login": "note-follower@test",
            "notification_type": "email",
            self.gf: [(6, 0, [self.env.ref("base.group_user").id])]})
        self.partner.message_subscribe(
            partner_ids=follower.partner_id.ids,
            subtype_ids=[self.env.ref("mail.mt_note").id])
        msg = self._agent_partner().message_post(
            body="internal note", subtype_xmlid="mail.mt_note")
        self.assertTrue(msg.id)
        self.assertTrue(msg.notification_ids.filtered(
            lambda n: n.notification_type == "email"))
