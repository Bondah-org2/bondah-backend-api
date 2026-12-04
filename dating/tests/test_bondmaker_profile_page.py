from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from dating.models import BondmakerSubscription, DocumentVerification, Report, UserMatch, Visibility

from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class BondmakerProfilePageTests(APITestCase):
    """The bondmaker's profile as a love seeker sees it."""

    def setUp(self):
        cache.clear()
        self.viewer = self.person("viewer")
        self.bm = self.person("bm", is_matchmaker=True, city="Lagos", country="Nigeria", address="1 Home Street")
        self.other_bm = self.person("other", is_matchmaker=True)
        for bondmaker in (self.bm, self.other_bm):
            DocumentVerification.objects.create(
                user=bondmaker, document_type="passport", status="approved", is_authentic=True
            )
        self.client.force_authenticate(self.viewer)

    def person(self, name, **extra):
        return User.objects.create_user(email=f"{name}@example.com", password="Pass123!", name=name, **extra)

    def visible(self, name, bondmaker=None, visibility="public", status="approved", days=10):
        owner = self.person(name)
        Visibility.objects.create(
            owner=owner, bondmaker=bondmaker or self.bm, visibility=visibility, status=status,
            expires_at=timezone.now() + timedelta(days=days),
        )
        return owner

    def page(self, bondmaker=None):
        return self.client.get(reverse("bondmaker-profile-page", args=[(bondmaker or self.bm).id]))

    def live(self, bondmaker=None):
        return self.client.get(reverse("bondmaker-live-profiles", args=[(bondmaker or self.bm).id]))

    def report(self, person, reason="spam"):
        return self.client.post(reverse("report-bondmaker", args=[person.id]), {"reason": reason}, format="json")

    def test_only_people_publicly_live_under_this_bondmaker(self):
        first, second = self.visible("first"), self.visible("second")
        self.visible("private", visibility="private")
        self.visible("waiting", status="pending")
        self.visible("ended", days=-1)
        self.visible("elsewhere", bondmaker=self.other_bm)
        gone = self.visible("gone")
        User.objects.filter(pk=gone.pk).update(is_active=False)

        res = self.live()
        self.assertEqual([row["id"] for row in res.data["results"]], [second.id, first.id])
        self.assertEqual(
            set(res.data["results"][0]), {"id", "name", "age", "bio", "profile_picture", "is_verified"}
        )
        self.assertEqual(self.page().data["live_profiles_count"], 2)

    def test_blocked_people_and_the_viewer_are_left_out(self):
        blocked, blocker = self.visible("blocked"), self.visible("blocker")
        UserMatch.objects.create(user1=self.viewer, user2=blocked, status="blocked", distance=0)
        UserMatch.objects.create(user1=blocker, user2=self.viewer, status="blocked", distance=0)
        Visibility.objects.create(
            owner=self.viewer, bondmaker=self.bm, visibility="public", status="approved",
            expires_at=timezone.now() + timedelta(days=5),
        )
        self.assertEqual(self.live().data["results"], [])
        self.assertEqual(self.page().data["live_profiles_count"], 0)

    def test_the_list_does_not_query_per_person(self):
        self.visible("a")
        with CaptureQueriesContext(connection) as one:
            self.live()
        for name in "bcd":
            self.visible(name)
        with self.assertNumQueries(len(one)):
            self.assertEqual(len(self.live().data["results"]), 4)

    def test_header(self):
        BondmakerSubscription.objects.create(user=self.viewer, bondmaker=self.bm, active=True)
        BondmakerSubscription.objects.create(user=self.person("left"), bondmaker=self.bm, active=False)
        data = self.page().json()
        self.assertEqual((data["location"], data["followers_count"], data["verified"]), ("Lagos, Nigeria", 1, True))
        self.assertNotIn("email", data)
        self.assertNotIn("address", data)

    def test_seekers_and_unverified_bondmakers_have_no_page(self):
        for person in (self.viewer, self.person("new_bm", is_matchmaker=True)):
            self.assertEqual(self.page(person).status_code, 404)
            self.assertEqual(self.live(person).status_code, 404)

    def test_sign_in_is_required(self):
        self.client.force_authenticate(None)
        for res in (self.page(), self.live(), self.report(self.bm)):
            self.assertEqual(res.status_code, 401)

    def test_report_reaches_team_bondah_once_until_decided(self):
        self.assertEqual(self.report(self.bm, "harassment").status_code, 201)
        again = self.report(self.bm)
        self.assertEqual((again.status_code, again.data["already"]), (200, True))
        report = Report.objects.get()
        self.assertEqual(
            (report.reporter, report.reported_user, report.reason, report.status),
            (self.viewer, self.bm, "harassment", "pending"),
        )
        Report.objects.update(status="dismissed")
        self.assertEqual(self.report(self.bm).status_code, 201)

    def test_bad_reports_are_refused(self):
        self.assertEqual(self.report(self.bm, "nonsense").status_code, 400)
        self.assertEqual(self.report(self.person("seeker")).status_code, 404)
        self.client.force_authenticate(self.bm)
        self.assertEqual(self.report(self.bm).status_code, 400)
        self.assertFalse(Report.objects.exists())
