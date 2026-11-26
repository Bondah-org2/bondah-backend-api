from datetime import timedelta
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from django.test import TestCase
from django.test.utils import override_settings
from dating.models import Activity, MatchRequest, UserMatch, BondmakerSubscription
from dating.services.dashboard import BondmakerDashboardService
from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class BondmakerDashboardRecentActivityTests(TestCase):
    """Tests for BondmakerDashboardService._get_recent_activity (Phase 5)."""

    def setUp(self):
        self.bondmaker = User.objects.create_user(
            email="bm@example.com",
            password="Pass123!",
            name="Bond Maker",
            is_matchmaker=True,
        )
        self.client_user = User.objects.create_user(
            email="client@example.com", password="Pass123!", name="Client One"
        )
        self.outsider = User.objects.create_user(
            email="outsider@example.com", password="Pass123!", name="Outsider"
        )
        BondmakerSubscription.objects.create(
            bondmaker=self.bondmaker,
            user=self.client_user,
            end_date=timezone.now() + timedelta(days=7),
            active=True,
        )

    def test_includes_activity_about_self_and_clients_only(self):
        """Recent activity = events about the bondmaker + events about their active clients."""
        Activity.objects.create(
            actor=self.bondmaker,
            recipient=self.bondmaker,
            action="match_made",
            metadata={"user1_name": "A", "user2_name": "B"},
        )
        Activity.objects.create(
            actor=self.outsider,
            recipient=self.client_user,
            action="profile_viewed",
            metadata={},
        )
        # Unrelated to this bondmaker — must not appear
        Activity.objects.create(
            actor=self.outsider,
            recipient=self.outsider,
            action="profile_viewed",
            metadata={},
        )

        recent = BondmakerDashboardService(self.bondmaker)._get_recent_activity()

        self.assertEqual(len(recent), 2)
        self.assertEqual({item["type"] for item in recent}, {"match_made", "profile_viewed"})
        self.assertTrue(all("message" in item and "time" in item for item in recent))

    def test_limits_to_five_most_recent(self):
        for _ in range(7):
            Activity.objects.create(
                actor=self.bondmaker,
                recipient=self.bondmaker,
                action="match_made",
                metadata={"user1_name": "A", "user2_name": "B"},
            )
        recent = BondmakerDashboardService(self.bondmaker)._get_recent_activity()
        self.assertEqual(len(recent), 5)


@override_settings(**TEST_OVERRIDES)
class MatchQueueViewTests(APITestCase):
    """Tests for GET /match-requests/queue/"""

    def setUp(self):
        self.url = reverse("match-queue")
        self.bondmaker = User.objects.create_user(
            email="bondmaker@example.com",
            password="Pass123!",
            name="Bond Maker",
            is_matchmaker=True,
        )
        self.other_bondmaker = User.objects.create_user(
            email="other_bondmaker@example.com",
            password="Pass123!",
            name="Other Bond",
            is_matchmaker=True,
        )
        self.requester = User.objects.create_user(
            email="requester@example.com", password="Pass123!", name="Ada Requester"
        )
        self.candidate = User.objects.create_user(
            email="candidate@example.com", password="Pass123!", name="Cy Candidate"
        )
        self.client.force_authenticate(user=self.bondmaker)

    def _create_pending_request(self, bondmaker):
        match_request = MatchRequest.objects.create(
            requester=self.requester,
            bondmaker=bondmaker,
            coins_charged=10,
            status="pending",
        )
        UserMatch.objects.create(
            match_request=match_request,
            user1=self.requester,
            user2=self.candidate,
            distance=5.0,
            match_score=87.5,
            status="pending",
        )
        return match_request

    def test_lists_pending_requests_for_this_bondmaker(self):
        self._create_pending_request(self.bondmaker)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["requester_name"], "Ada Requester")
        self.assertEqual(results[0]["candidate_name"], "Cy Candidate")
        self.assertEqual(results[0]["match_score"], 87.5)

    def test_excludes_other_bondmakers_requests(self):
        """A bondmaker never sees another bondmaker's queue."""
        self._create_pending_request(self.other_bondmaker)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 0)

    def test_excludes_non_pending_requests(self):
        """Only requests still awaiting a decision belong in the queue."""
        match_request = self._create_pending_request(self.bondmaker)
        match_request.status = "accepted"
        match_request.save(update_fields=["status"])
        response = self.client.get(self.url)
        self.assertEqual(len(response.data["results"]), 0)

    def test_unauthenticated_request_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)



# The leaderboard is covered by test_leaderboard.py (weighted score, phase 8).


@override_settings(**TEST_OVERRIDES)
class PublicBondmakerListTests(APITestCase):
    """Tests for GET /bondmaker/list/ (love seeker Explore)."""

    def setUp(self):
        from dating.models import DocumentVerification

        self.url = reverse("public-bondmaker-list")
        self.seeker = User.objects.create_user(
            email="seeker@example.com", password="Pass123!", name="Seeker"
        )
        self.bondmaker = User.objects.create_user(
            email="verified_bm@example.com",
            password="Pass123!",
            name="Verified Bond",
            is_matchmaker=True,
        )
        self.unverified = User.objects.create_user(
            email="pending_bm@example.com",
            password="Pass123!",
            name="Pending Bond",
            is_matchmaker=True,
        )
        # Two approved documents: the bondmaker must still appear once.
        for doc_type in ("passport", "national_id"):
            DocumentVerification.objects.create(
                user=self.bondmaker,
                document_type=doc_type,
                status="approved",
                is_authentic=True,
            )
        DocumentVerification.objects.create(
            user=self.unverified, document_type="passport", status="pending"
        )
        self.client.force_authenticate(user=self.seeker)

    def test_lists_only_verified_bondmakers_with_verified_flag(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual([row["id"] for row in results], [self.bondmaker.id])
        self.assertIs(results[0]["verified"], True)

    def _approve(self, user):
        from dating.models import DocumentVerification

        DocumentVerification.objects.create(
            user=user, document_type="passport", status="approved", is_authentic=True
        )

    def test_search_matches_name_and_interest(self):
        from dating.models import Specialisation

        lavender, _ = Specialisation.objects.get_or_create(category="lavender")
        self.bondmaker.specialisations.add(lavender)
        other = User.objects.create_user(
            email="other_bm@example.com", password="Pass123!", name="Zed Other", is_matchmaker=True
        )
        self._approve(other)

        by_name = self.client.get(self.url, {"search": "verified bo"}).data["results"]
        by_key = self.client.get(self.url, {"search": "lavender"}).data["results"]
        by_label = self.client.get(self.url, {"search": "Lavender Marriage"}).data["results"]

        self.assertEqual([r["id"] for r in by_name], [self.bondmaker.id])
        self.assertEqual([r["id"] for r in by_key], [self.bondmaker.id])
        self.assertEqual([r["id"] for r in by_label], [self.bondmaker.id])

    def test_recent_photos_only_when_asked_and_only_visible_posts(self):
        from dating.models import Post

        old = Post.objects.create(author=self.bondmaker, content="old", image_urls=["https://x/old.jpg"])
        Post.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))
        Post.objects.create(
            author=self.bondmaker, content="hidden", image_urls=["https://x/hidden.jpg"], visibility="followers"
        )
        Post.objects.create(author=self.bondmaker, content="text only")
        Post.objects.create(
            author=self.bondmaker, content="new", image_urls=["https://x/a.jpg", "https://x/b.jpg"]
        )

        plain = self.client.get(self.url).data["results"][0]
        self.assertEqual(plain["recent_photos"], [])

        photos = self.client.get(self.url, {"with_photos": "1"}).data["results"][0]["recent_photos"]
        self.assertEqual(
            photos,
            [
                {"url": "https://x/a.jpg", "is_new": True},
                {"url": "https://x/b.jpg", "is_new": True},
                {"url": "https://x/old.jpg", "is_new": False},
            ],
        )

    def test_recent_photos_capped_and_no_per_row_queries(self):
        from dating.models import Post

        for i in range(3):
            Post.objects.create(
                author=self.bondmaker, content=str(i), image_urls=[f"https://x/{i}a.jpg", f"https://x/{i}b.jpg"]
            )
        for n in range(5):
            bm = User.objects.create_user(
                email=f"bm{n}@example.com", password="Pass123!", name=f"Bm {n}", is_matchmaker=True
            )
            self._approve(bm)
            Post.objects.create(author=bm, content="p", image_urls=["https://x/p.jpg"])

        self.client.get(self.url, {"with_photos": "1"})  # warm caches (content types etc.)
        with self.assertNumQueries(self._list_queries()):
            response = self.client.get(self.url, {"with_photos": "1"})

        rows = {r["id"]: r for r in response.data["results"]}
        self.assertEqual(len(rows[self.bondmaker.id]["recent_photos"]), 4)

    def _list_queries(self):
        """Queries for one page, measured with a single bondmaker row; adding
        rows must not add queries."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self.url, {"with_photos": "1", "page_size": 1})
        return len(ctx.captured_queries)

    def test_filters_gender_country_and_ordering(self):
        self.bondmaker.gender, self.bondmaker.country = "female", "Nigeria"
        self.bondmaker.save(update_fields=["gender", "country"])
        newer = User.objects.create_user(
            email="newer_bm@example.com", password="Pass123!", name="Newer", is_matchmaker=True,
            gender="male", country="Ghana",
        )
        self._approve(newer)

        def ids(**params):
            return [r["id"] for r in self.client.get(self.url, params).data["results"]]

        self.assertEqual(ids(gender="female"), [self.bondmaker.id])
        self.assertEqual(ids(gender="male"), [newer.id])
        self.assertEqual(set(ids(gender="anything")), {self.bondmaker.id, newer.id})
        self.assertEqual(ids(ordering="newest"), [newer.id, self.bondmaker.id])

        # The seeker has no country yet: "my country" finds nobody.
        self.assertEqual(ids(same_country="1"), [])
        self.seeker.country = "nigeria"
        self.seeker.save(update_fields=["country"])
        self.assertEqual(ids(same_country="1"), [self.bondmaker.id])
