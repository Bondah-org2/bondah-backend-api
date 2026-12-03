"""Daily tasks complete themselves from what the bondmaker really does."""

from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from dating.models import BondmakerTaskCompletion, Chat, SuggestedMatch, UserProfileView
from dating.services import daily_tasks

from .test_suggestions import SuggestionFixture, make_user, visible


class DailyTaskTests(SuggestionFixture):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(self.bondmaker)
        self.today = daily_tasks._today()

    def overview(self):
        res = self.client.get(reverse("daily-tasks"))
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def task(self, key):
        return next(t for t in self.overview()["tasks"] if t["key"] == key)

    def complete(self, days_ago, task=daily_tasks.POST_STORY):
        BondmakerTaskCompletion.objects.create(
            bondmaker=self.bondmaker, task_name=task, period_start=self.today - timedelta(days=days_ago)
        )

    def seekers(self, count):
        people = [make_user(f"new{i}@example.com", f"New {i}") for i in range(count)]
        for person in people:
            visible(person, self.other_bm)
        return people

    def review(self, user_id):
        return self.client.post(reverse("daily-tasks-profile-reviewed"), {"user_id": user_id}, format="json")

    def test_a_new_day_starts_empty(self):
        data = self.overview()
        self.assertEqual([t["key"] for t in data["tasks"]], list(daily_tasks.TARGETS))
        self.assertFalse(any(t["completed"] or t["progress"] for t in data["tasks"]))
        self.assertEqual((data["streak"], data["active_days"]), (0, []))

    def test_only_approved_bondmakers(self):
        self.client.force_authenticate(self.seeker)
        self.assertEqual(self.client.get(reverse("daily-tasks")).status_code, 403)

    def test_reviewing_five_different_profiles(self):
        people = self.seekers(5)
        for person in people[:4]:
            self.assertEqual(self.review(person.id).status_code, 200)
        self.review(people[0].id)  # again: not a new profile
        self.assertEqual(self.task("review_profiles"), {"key": "review_profiles", "target": 5, "progress": 4, "completed": False})
        self.review(people[4].id)
        self.assertTrue(self.task("review_profiles")["completed"])
        self.assertEqual(self.overview()["streak"], 1)

    def test_a_profile_outside_explore_is_refused(self):
        hidden = make_user("hidden@example.com", "Hidden")
        self.assertEqual(self.review(hidden.id).status_code, 404)
        self.assertFalse(UserProfileView.objects.filter(viewer=self.bondmaker).exists())

    @patch("dating.tasks.push_update.delay")
    def test_sending_suggestions(self, _push):
        clients = [make_user(f"c{i}@example.com", f"Client {i}") for i in range(5)]
        for person in clients:
            visible(person, self.bondmaker)
        url = reverse("match_suggest")

        def suggest(people):
            return self.client.post(
                url, {"suggested_user_id": self.seeker.id, "client_ids": [p.id for p in people]}, format="json"
            )

        self.assertEqual(suggest(clients[:3]).status_code, 201)
        self.assertEqual(self.task("send_suggestions")["progress"], 3)
        self.assertEqual(suggest(clients[3:]).status_code, 201)
        self.assertTrue(self.task("send_suggestions")["completed"])
        # Stays done even if the suggestions go away
        SuggestedMatch.objects.all().delete()
        self.assertTrue(self.task("send_suggestions")["completed"])

    def test_following_up_needs_a_match_from_before_today(self):
        chat = Chat.objects.create(chat_type="matchmaker_intro", created_by=self.bondmaker)
        chat.participants.set([self.bondmaker, self.seeker, self.client_user])

        def say():
            res = self.client.post(
                reverse("chat-send", args=[chat.id]), {"message_type": "text", "content": "How is it going?"}, format="json"
            )
            self.assertEqual(res.status_code, 201, res.content)

        say()
        self.assertFalse(self.task("follow_up")["completed"])
        Chat.objects.filter(pk=chat.pk).update(created_at=timezone.now() - timedelta(days=2))
        say()
        self.assertTrue(self.task("follow_up")["completed"])

    def test_posting_a_story(self):
        res = self.client.post(reverse("bondstory-posts-list"), {"content": "Hello"}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(self.task("post_story")["completed"])

    def test_sharing_an_invite_twice_counts_once(self):
        for _ in range(2):
            res = self.client.post(reverse("daily-tasks-invite-shared"))
            self.assertEqual(res.status_code, 200)
        self.assertTrue(self.task("invite")["completed"])
        self.assertEqual(BondmakerTaskCompletion.objects.count(), 1)

    def test_streak_survives_until_today_ends(self):
        for days_ago in (1, 2, 3, 5):
            self.complete(days_ago)
        self.complete(1, daily_tasks.INVITE)  # two tasks on one day are one day
        self.assertEqual(self.overview()["streak"], 3)
        self.complete(0)
        self.assertEqual(self.overview()["streak"], 4)

    def test_a_missed_day_ends_the_streak(self):
        self.complete(2)
        self.assertEqual(self.overview()["streak"], 0)

    def test_active_days_are_this_months_only(self):
        self.complete(0)
        self.complete(self.today.day)  # the last day of the previous month
        self.assertEqual(self.overview()["active_days"], [self.today.day])

    def test_a_failure_never_breaks_the_action(self):
        with patch("dating.services.daily_tasks._progress", side_effect=RuntimeError), self.assertLogs(
            "dating.services.daily_tasks", "ERROR"
        ):
            res = self.client.post(reverse("bondstory-posts-list"), {"content": "Hello"}, format="json")
        self.assertEqual(res.status_code, 201)
