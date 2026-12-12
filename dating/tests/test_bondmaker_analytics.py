from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test.utils import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from dating.models import BondmakerSubscription, MatchRequest, PlatformSettings, WalletTransaction
from dating.services.analytics import BondmakerAnalyticsService
from dating.services.analytics_constants import CHART_POINTS
from dating.services.bondmaker_levels import MATCHES_PER_LEVEL, progress_for
from dating.services.dashboard import BondmakerDashboardService

from .base import TEST_OVERRIDES

User = get_user_model()


class LevelProgressTests(TestCase):
    def test_new_bondmaker_has_a_whole_level_to_go(self):
        progress = progress_for(0)
        self.assertEqual(progress.level, 1)
        self.assertEqual(progress.matches_to_next_level, MATCHES_PER_LEVEL)
        self.assertEqual(progress.progress_percentage, 0)

    def test_reaching_a_level_starts_the_next_one(self):
        progress = progress_for(MATCHES_PER_LEVEL)
        self.assertEqual(progress.level, 2)
        self.assertEqual(progress.matches_to_next_level, MATCHES_PER_LEVEL)

    def test_part_way(self):
        progress = progress_for(MATCHES_PER_LEVEL + 10)
        self.assertEqual(progress.matches_to_next_level, MATCHES_PER_LEVEL - 10)
        self.assertEqual(progress.progress_percentage, 20)


@override_settings(**TEST_OVERRIDES)
class BondmakerAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.bondmaker = User.objects.create_user(
            email="bm@example.com", password="Pass123!", name="Bond Maker", is_matchmaker=True
        )
        self.seeker = User.objects.create_user(email="s@example.com", password="Pass123!", name="Seeker")
        self.now = timezone.now()

    def _accepted(self, decided_days_ago, count=1):
        for _ in range(count):
            request = MatchRequest.objects.create(
                requester=self.seeker, bondmaker=self.bondmaker, coins_charged=10, status="accepted"
            )
            MatchRequest.objects.filter(pk=request.pk).update(
                decided_at=self.now - timedelta(days=decided_days_ago),
                created_at=self.now - timedelta(days=decided_days_ago + 1),
            )

    def _follow(self, email, started_days_ago, active=True):
        user = User.objects.create_user(email=email, password="Pass123!", name=email)
        follow = BondmakerSubscription.objects.create(bondmaker=self.bondmaker, user=user, active=active)
        BondmakerSubscription.objects.filter(pk=follow.pk).update(
            start_date=self.now - timedelta(days=started_days_ago),
            end_date=None if active else self.now - timedelta(days=1),
        )

    def test_counts_only_the_chosen_period(self):
        self._accepted(5, count=2)
        self._accepted(45)
        thirty = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()
        sixty = BondmakerAnalyticsService(self.bondmaker, days=60).get_analytics()
        self.assertEqual(thirty["matches"], 2)
        self.assertEqual(sixty["matches"], 3)

    def test_matches_count_when_accepted_not_when_requested(self):
        request = MatchRequest.objects.create(
            requester=self.seeker, bondmaker=self.bondmaker, coins_charged=10, status="accepted"
        )
        MatchRequest.objects.filter(pk=request.pk).update(
            created_at=self.now - timedelta(days=40), decided_at=self.now - timedelta(days=2)
        )
        self.assertEqual(BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()["matches"], 1)

    def test_new_and_net_followers(self):
        self._follow("a@example.com", started_days_ago=3)
        self._follow("b@example.com", started_days_ago=100)
        self._follow("c@example.com", started_days_ago=10, active=False)
        data = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()
        self.assertEqual(data["new_followers"], 2)
        self.assertEqual(data["net_followers"], 2)

    def test_levels_unlocked_in_the_period(self):
        self._accepted(90, count=MATCHES_PER_LEVEL - 1)
        self._accepted(2, count=2)
        data = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()
        self.assertEqual(data["levels_unlocked"], 1)

    def test_earnings_are_credited_income_at_the_cash_rate(self):
        PlatformSettings.objects.update_or_create(pk=1, defaults={"coin_cash_rate_usd": Decimal("0.05")})
        cache.clear()
        WalletTransaction.objects.create(
            user=self.bondmaker, tx_type="credit", amount=100, payment_method="match_request_earning",
            status="completed",
        )
        WalletTransaction.objects.create(
            user=self.bondmaker, tx_type="credit", amount=40, payment_method="gift_converted",
            status="completed",
        )
        # Bought coins are not income
        WalletTransaction.objects.create(
            user=self.bondmaker, tx_type="credit", amount=500, payment_method="purchase", status="completed",
        )
        data = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()
        self.assertEqual(data["earnings_coins"], 140)
        self.assertEqual(data["earnings"], 7.0)

    def test_earnings_without_a_cash_rate_show_as_zero_dollars(self):
        # Withdrawals closed: no rate set yet. Analytics must still load.
        PlatformSettings.objects.update_or_create(pk=1, defaults={"coin_cash_rate_usd": None})
        cache.clear()
        WalletTransaction.objects.create(
            user=self.bondmaker, tx_type="credit", amount=100, payment_method="match_request_earning",
            status="completed",
        )
        data = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()
        self.assertEqual(data["earnings_coins"], 100)
        self.assertEqual(data["earnings"], 0.0)
        self.assertEqual(sum(point["earnings"] for point in data["chart_data"]), 0.0)

    def test_chart_covers_the_period_in_even_slices(self):
        self._accepted(0)
        self._accepted(170)
        chart = BondmakerAnalyticsService(self.bondmaker, days=180).get_analytics()["chart_data"]
        self.assertEqual(len(chart), CHART_POINTS)
        self.assertEqual(sum(point["matches"] for point in chart), 2)
        self.assertEqual(chart[-1]["matches"], 1)
        self.assertEqual(chart[-1]["date"], (timezone.localdate() - timedelta(days=5)).isoformat())

    def test_dashboard_level_for_a_new_bondmaker(self):
        data = BondmakerDashboardService(self.bondmaker)._get_level_metrics()
        self.assertEqual(data["matches_to_next_level"], MATCHES_PER_LEVEL)
        self.assertEqual(data["progress_to_next_level"], 0)

    def test_accepting_a_match_refreshes_every_period(self):
        for days in (30, 180):
            BondmakerAnalyticsService(self.bondmaker, days=days).get_analytics()
        self._accepted(1)  # update() skips signals, so save once more
        MatchRequest.objects.filter(bondmaker=self.bondmaker).first().save()
        self.assertEqual(BondmakerAnalyticsService(self.bondmaker, days=180).get_analytics()["matches"], 1)


@override_settings(**TEST_OVERRIDES)
class BondmakerAnalyticsViewTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.bondmaker = User.objects.create_user(
            email="bm@example.com", password="Pass123!", name="Bond Maker", is_matchmaker=True
        )
        self.client.force_authenticate(self.bondmaker)

    def test_periods(self):
        from dating.permissions import IsApprovedBondmaker
        from unittest import mock

        with mock.patch.object(IsApprovedBondmaker, "has_permission", return_value=True):
            for days in (30, 60, 120, 180):
                response = self.client.get("/api/v1/bondmaker/analytics/", {"days": days})
                self.assertEqual(response.status_code, 200, days)
                self.assertEqual(len(response.data["chart_data"]), CHART_POINTS)
            self.assertEqual(self.client.get("/api/v1/bondmaker/analytics/", {"days": 90}).status_code, 400)


@override_settings(**TEST_OVERRIDES)
class BondmakerInsightTests(TestCase):
    def setUp(self):
        cache.clear()
        self.bondmaker = User.objects.create_user(
            email="bm@example.com", password="Pass123!", name="Bond Maker", is_matchmaker=True
        )

    def _follower(self, email, **fields):
        user = User.objects.create_user(email=email, password="Pass123!", name=email, **fields)
        BondmakerSubscription.objects.create(bondmaker=self.bondmaker, user=user, active=True)
        return user

    def test_trending_stories_rank_reactions_in_the_period(self):
        from dating.models import Post, PostComment, PostInteraction

        fan = self._follower("fan@example.com")
        liked = Post.objects.create(author=self.bondmaker, content="liked")
        talked = Post.objects.create(author=self.bondmaker, content="talked about")
        Post.objects.create(author=self.bondmaker, content="quiet")
        PostInteraction.objects.create(user=fan, post=liked, interaction_type="like")
        for _ in range(2):
            PostComment.objects.create(author=fan, post=talked, content="hi")

        stories = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()["trending_stories"]
        self.assertEqual([s["content"] for s in stories["viral"]], ["talked about", "liked"])
        self.assertEqual([s["content"] for s in stories["likes"]], ["liked"])
        self.assertEqual(stories["comments"][0]["comments"], 2)

    def test_follower_breakdown(self):
        today = timezone.localdate()
        self._follower("a@example.com", gender="female", date_of_birth=today.replace(year=today.year - 30), country="Ghana")
        self._follower("b@example.com", gender="female", country="Ghana")
        self._follower("c@example.com", gender="male", date_of_birth=today.replace(year=today.year - 20))
        gone = self._follower("d@example.com", gender="male")
        BondmakerSubscription.objects.filter(user=gone).update(active=False)

        data = BondmakerAnalyticsService(self.bondmaker, days=30).get_analytics()["follower_breakdown"]
        self.assertEqual(data["gender"], [{"key": "female", "count": 2}, {"key": "male", "count": 1}])
        self.assertEqual(
            {row["key"]: row["count"] for row in data["age"]}, {"18-24": 1, "25-34": 1, "unknown": 1}
        )
        self.assertEqual(data["location"][0], {"key": "Ghana", "count": 2})
