from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from dating.models import DocumentVerification, MatchRequest
from dating.services import bondmaker_badges
from dating.services.bondmaker_badges import BADGES, top_badge_key
from dating.services.bondmaker_levels import MATCHES_PER_LEVEL
from dating.services.dashboard import BondmakerDashboardService

from .base import TEST_OVERRIDES

User = get_user_model()

# One match per level keeps the thresholds small: 1, 9, 24, 44, 69 matches.
SMALL_LEVELS = mock.patch.object(bondmaker_badges, "MATCHES_PER_LEVEL", 1)


@override_settings(**TEST_OVERRIDES)
class BondmakerBadgeTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.bm = self.person("bm", is_matchmaker=True)
        self.seeker = self.person("seeker")
        self.now = timezone.now()

    def person(self, name, **extra):
        return User.objects.create_user(email=f"{name}@example.com", password="Pass123!", name=name.title(), **extra)

    def matches(self, count, bondmaker=None, status="accepted"):
        rows = MatchRequest.objects.bulk_create(
            MatchRequest(requester=self.seeker, bondmaker=bondmaker or self.bm, coins_charged=1, status=status)
            for _ in range(count)
        )
        # The nth match was decided n days after the first
        for n, row in enumerate(rows):
            MatchRequest.objects.filter(pk=row.pk).update(decided_at=self.now - timedelta(days=count - n))
        return rows

    def showroom(self):
        self.client.force_authenticate(self.bm)
        return self.client.get(reverse("bondmaker-badges"))

    def test_thresholds_follow_levels(self):
        self.assertEqual([b.key for b in BADGES], ["connector", "professional", "expert", "senior", "principal"])
        self.assertEqual(BADGES[0].min_matches, 1)  # level 1 is the start, so it takes a first match
        self.assertEqual(BADGES[1].min_matches, 9 * MATCHES_PER_LEVEL)
        self.assertIsNone(top_badge_key(0))
        self.assertEqual(top_badge_key(1), "connector")
        self.assertEqual(top_badge_key(BADGES[2].min_matches), "expert")
        self.assertEqual(top_badge_key(10**6), "principal")

    def test_new_bondmaker_has_none(self):
        body = self.showroom().json()
        self.assertEqual(body["full_name"], "Bm")
        self.assertEqual(body["total_matches"], 0)
        self.assertEqual([b["earned"] for b in body["badges"]], [False] * 5)
        self.assertIsNone(body["badges"][0]["earned_at"])

    def test_earned_dates_are_the_matches_that_reached_them(self):
        with SMALL_LEVELS:
            rows = self.matches(10)
            body = self.showroom().json()
        earned = [b for b in body["badges"] if b["earned"]]
        self.assertEqual([b["key"] for b in earned], ["connector", "professional"])
        first = MatchRequest.objects.get(pk=rows[0].pk).decided_at
        ninth = MatchRequest.objects.get(pk=rows[8].pk).decided_at
        self.assertEqual(earned[0]["earned_at"][:10], first.date().isoformat())
        self.assertEqual(earned[1]["earned_at"][:10], ninth.date().isoformat())

    def test_successful_matches_still_count(self):
        """Mark as successful moves a match to completed; it must not lose the badge or level."""
        self.matches(1, status="completed")
        body = self.showroom().json()
        self.assertTrue(body["badges"][0]["earned"])
        self.assertEqual(BondmakerDashboardService(self.bm)._get_level_metrics()["badge"], "connector")

    def test_rejected_matches_do_not_count(self):
        self.matches(3, status="rejected")
        self.assertFalse(self.showroom().json()["badges"][0]["earned"])

    def test_owned_by_share_of_bondmakers(self):
        other = self.person("other", is_matchmaker=True)
        self.person("third", is_matchmaker=True)
        self.person("fourth", is_matchmaker=True)
        self.matches(1, bondmaker=other)
        badges = self.showroom().json()["badges"]
        self.assertEqual(badges[0]["owned_by_percent"], 25.0)
        self.assertEqual(badges[1]["owned_by_percent"], 0.0)

    def test_love_seekers_are_refused(self):
        self.client.force_authenticate(self.seeker)
        self.assertEqual(self.client.get(reverse("bondmaker-badges")).status_code, 403)

    def test_public_list_shows_each_badge_in_one_query(self):
        bondmakers = [self.person(f"pub{i}", is_matchmaker=True) for i in range(4)]
        for bm in bondmakers:
            DocumentVerification.objects.create(
                user=bm, document_type="passport", status="approved", is_authentic=True
            )
        self.matches(1, bondmaker=bondmakers[0])
        self.client.force_authenticate(self.seeker)
        url = reverse("bondmaker-profile-page", args=[bondmakers[0].id])
        self.assertEqual(self.client.get(url).json()["badge"], "connector")
        url = reverse("bondmaker-profile-page", args=[bondmakers[1].id])
        self.assertIsNone(self.client.get(url).json()["badge"])

        from dating.serializers import PublicBondmakerProfileSerializer

        with CaptureQueriesContext(connection) as queries:
            data = PublicBondmakerProfileSerializer(User.objects.filter(pk__in=[b.id for b in bondmakers]), many=True).data
            badge_queries = [q for q in queries.captured_queries if "matchrequest" in q["sql"].lower()]
        self.assertEqual(len(badge_queries), 1)
        self.assertEqual(sorted(str(d["badge"]) for d in data), ["None", "None", "None", "connector"])
