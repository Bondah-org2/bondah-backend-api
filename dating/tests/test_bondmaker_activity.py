"""Bondmaker Activity Feed entries for match requests, visibility requests
and new followers."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from dating.models import Activity
from dating.services import match_service, wallet_service

from .base import TEST_OVERRIDES

User = get_user_model()


def make_user(email, name, **extra):
    return User.objects.create_user(email=email, password="Pass123!", name=name, **extra)


@override_settings(**TEST_OVERRIDES)
class BondmakerActivityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.seeker = make_user("seeker@example.com", "Ama")
        self.client_user = make_user("client@example.com", "Kofi")
        self.bondmaker = make_user("bm@example.com", "Esi", is_matchmaker=True)

    def entries(self, action):
        return Activity.objects.filter(recipient=self.bondmaker, action=action)

    def test_match_request(self):
        wallet_service.credit(self.seeker, 5, kind="purchase", idempotency_key="seed")
        request, _ = match_service.create_match_request(
            requester=self.seeker, bondmaker=self.bondmaker, target_user=self.client_user, coins=1
        )
        entry = self.entries("match_request").get()
        self.assertEqual(entry.actor, self.seeker)
        self.assertEqual(entry.metadata["candidate_name"], "Kofi")
        self.assertEqual(entry.metadata["match_request_id"], request.id)

    @patch("dating.serializers.visibility.notify_user")
    def test_public_visibility_request(self, _notify):
        self.client.force_authenticate(self.seeker)
        response = self.client.post(
            reverse("set-visibility"), {"bondmaker_id": self.bondmaker.id, "visibility": "public"}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)
        entry = self.entries("visibility_request").get()
        self.assertEqual(entry.actor, self.seeker)
        self.assertEqual(entry.metadata["visibility"], "public")
        self.assertFalse(entry.metadata["is_renewal"])

    @patch("dating.serializers.visibility.notify_user")
    def test_failed_private_request_leaves_no_entry(self, _notify):
        self.client.force_authenticate(self.seeker)  # no coins
        response = self.client.post(
            reverse("set-visibility"), {"bondmaker_id": self.bondmaker.id, "visibility": "private"}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.entries("visibility_request").exists())

    def test_follow_is_one_entry_even_when_toggled(self):
        self.client.force_authenticate(self.seeker)
        for _ in range(3):  # follow, unfollow, follow
            self.client.post(reverse("follow-toggle"), {"bondmaker": self.bondmaker.id}, format="json")
        entry = self.entries("new_follower").get()
        self.assertEqual(entry.actor, self.seeker)

    def test_level_unlocked_once_per_level(self):
        from dating.models import MatchRequest
        from dating.services import bondmaker_activity
        from dating.services.bondmaker_levels import MATCHES_PER_LEVEL

        MatchRequest.objects.bulk_create(
            MatchRequest(requester=self.seeker, bondmaker=self.bondmaker, coins_charged=1, status="accepted")
            for _ in range(MATCHES_PER_LEVEL)
        )
        bondmaker_activity.level_unlocked_if_reached(self.bondmaker.id)
        bondmaker_activity.level_unlocked_if_reached(self.bondmaker.id)
        self.assertEqual(self.entries("level_unlocked").get().metadata["level"], 2)

    def test_bondmaker_feed_filter(self):
        Activity.objects.create(actor=self.seeker, recipient=self.bondmaker, action="new_follower", metadata={})
        Activity.objects.create(
            actor=self.seeker, recipient=self.bondmaker, action="visibility_ending", metadata={"days": 2}
        )
        self.client.force_authenticate(self.bondmaker)
        response = self.client.get(reverse("activity-feed"), {"kind": "bondmaker"})
        self.assertEqual([row["action"] for row in response.data["results"]], ["new_follower"])
