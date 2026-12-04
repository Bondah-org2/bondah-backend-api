"""Bondmakers write to Team Bondah; admins answer from one shared account."""

import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from dating.models import BondmakerAgreementAcceptance, Chat, SupportThread
from dating.services import support_service

from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class SupportChatTests(APITestCase):
    def setUp(self):
        cache.clear()
        push = patch("dating.views.chat.send_chat_message_push.delay")
        self.push = push.start()
        self.addCleanup(push.stop)
        self.bm = User.objects.create_user(email="bm@example.com", password="Pass123!", name="Esi", is_matchmaker=True)
        self.seeker = User.objects.create_user(email="s@example.com", password="Pass123!", name="Ama")
        self.admin = User.objects.create_user(
            email="admin@example.com", password="Pass123!", name="Kwame Admin", is_staff=True, is_principal_admin=True
        )

    def open(self, user=None):
        self.client.force_authenticate(user or self.bm)
        return self.client.post(reverse("support-chat"))

    def write(self, text="I need help", chat_id=None):
        chat_id = chat_id or self.open().json()["chat_id"]
        return self.client.post(
            reverse("chat-send", args=[chat_id]), {"message_type": "text", "content": text}, format="json"
        )

    def as_admin(self):
        self.client.force_authenticate(self.admin)

    def threads(self, **params):
        self.as_admin()
        return self.client.get(reverse("admin-support"), params).json()["results"]

    def reply(self, thread, text="Hello Esi", **extra):
        self.as_admin()
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("admin-support-reply", args=[thread.pk]), {"content": text, **extra}, format="json"
            )

    def test_one_thread_per_bondmaker(self):
        first = self.open()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.open().json(), first.json())
        self.assertEqual(Chat.objects.filter(chat_type="support").count(), 1)

    def test_love_seekers_have_no_support_chat(self):
        self.assertEqual(self.open(self.seeker).status_code, 403)

    def test_open_before_signing_the_agreement(self):
        BondmakerAgreementAcceptance.objects.all().delete()
        self.assertEqual(self.open().status_code, 200)

    def test_an_empty_thread_is_not_in_the_admin_inbox(self):
        self.open()
        self.assertEqual(self.threads(status="all"), [])

    def test_question_and_answer(self):
        self.assertEqual(self.write().status_code, 201)
        thread = SupportThread.objects.get()
        (row,) = self.threads()
        self.assertEqual((row["user"]["email"], row["last_message"]), ("bm@example.com", "I need help"))
        self.assertIsNotNone(row["waiting_since"])
        self.assertEqual(self.client.get(reverse("admin-support-stats")).json(), {"waiting": 1})

        res = self.reply(thread)
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.json()["from_team"])
        self.assertEqual(res.json()["written_by"], "Kwame Admin")
        self.push.assert_called_with(res.json()["id"])
        self.assertEqual(self.threads(), [])
        self.assertEqual(len(self.threads(status="open")), 1)

        # The bondmaker sees Team Bondah, never the admin
        self.client.force_authenticate(self.bm)
        inbox = self.client.get(reverse("chat-list"), {"chat_type": "support"})
        (chat,) = inbox.json()["results"]
        self.assertEqual((chat["unread_count"], chat["last_message"]["sender"]["name"]), (1, "Team Bondah"))
        self.assertNotIn("Kwame", inbox.content.decode())
        history = self.client.get(reverse("chat-messages", args=[chat["id"]]))
        self.assertNotIn("Kwame", history.content.decode())

    def test_admin_reads_the_whole_thread(self):
        self.write("One")
        thread = SupportThread.objects.get()
        self.reply(thread, "Two")
        data = self.client.get(reverse("admin-support-messages", args=[thread.pk])).json()
        self.assertEqual([(m["content"], m["from_team"]) for m in data["results"]], [("One", False), ("Two", True)])
        self.assertFalse(data["has_more"])

    def test_a_message_the_admin_had_not_seen_still_waits(self):
        seen = self.write("First").json()["seq"]
        self.write("Second", chat_id=SupportThread.objects.get().chat_id)
        thread = SupportThread.objects.get()
        self.reply(thread, last_seen_seq=seen)
        self.assertEqual(len(self.threads()), 1)

    def test_a_retried_reply_is_sent_once(self):
        self.write()
        thread = SupportThread.objects.get()
        key = str(uuid.uuid4())
        self.assertEqual(self.reply(thread, client_message_id=key).status_code, 201)
        self.assertEqual(self.reply(thread, client_message_id=key).status_code, 200)
        self.assertEqual(thread.chat.messages.count(), 2)

    def test_writing_again_reopens_a_resolved_thread(self):
        self.write()
        thread = SupportThread.objects.get()
        self.as_admin()
        self.client.post(reverse("admin-support-status", args=[thread.pk]), {"status": "resolved"}, format="json")
        self.assertEqual(self.threads(), [])
        self.assertEqual(len(self.threads(status="resolved")), 1)
        self.write("One more thing")
        thread.refresh_from_db()
        self.assertEqual(thread.status, "open")
        self.assertIsNotNone(thread.waiting_since)

    def test_only_the_admin_team_reads_threads(self):
        self.write()
        pk = SupportThread.objects.get().pk
        self.client.force_authenticate(self.bm)
        for url in (reverse("admin-support"), reverse("admin-support-stats"), reverse("admin-support-messages", args=[pk])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(
            self.client.post(reverse("admin-support-reply", args=[pk]), {"content": "x"}, format="json").status_code, 403
        )

    def test_a_restricted_bondmaker_can_write_to_support_only(self):
        other = Chat.objects.create(chat_type="direct", created_by=self.bm)
        other.participants.set([self.bm, self.seeker])
        User.objects.filter(pk=self.bm.pk).update(status="restricted")
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.bm).access_token}")

        opened = self.client.post(reverse("support-chat"))
        self.assertEqual(opened.status_code, 200, opened.content)
        self.assertEqual(self.write(chat_id=opened.json()["chat_id"]).status_code, 201)
        refused = self.write(chat_id=other.id)
        self.assertEqual((refused.status_code, refused.json()["code"]), (403, "account_restricted"))

    def test_the_team_account_cannot_sign_in_and_is_not_listed(self):
        team = support_service.team_user()
        self.assertFalse(team.is_active or team.has_usable_password())
        self.as_admin()
        emails = [u["email"] for u in self.client.get(reverse("admin-users")).json()["results"]]
        self.assertNotIn(team.email, emails)
