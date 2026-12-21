from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from dating.models import MatchRequest, Report, SuggestedMatch, UserVerificationStatus, Visibility
from dating.services import match_service, wallet_service

from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class SeekerPublicProfileTests(APITestCase):
    """GET users/<id>/public/ and the verified flag on Match Suggestions."""

    def setUp(self):
        self.viewer = User.objects.create_user(email="viewer@example.com", password="Pass123!", name="Viewer")
        self.public = User.objects.create_user(email="public@example.com", password="Pass123!", name="Public")
        self.suggested = User.objects.create_user(email="sugg@example.com", password="Pass123!", name="Sugg")
        self.hidden = User.objects.create_user(email="hidden@example.com", password="Pass123!", name="Hidden")
        self.bondmaker = User.objects.create_user(
            email="bm@example.com", password="Pass123!", name="Bm", is_matchmaker=True
        )
        later = timezone.now() + timedelta(days=10)
        Visibility.objects.create(
            owner=self.public, bondmaker=self.bondmaker, visibility="public", status="approved", expires_at=later
        )
        # Private visibility does not make someone viewable by other seekers.
        Visibility.objects.create(
            owner=self.hidden, bondmaker=self.bondmaker, visibility="private", status="approved", expires_at=later
        )
        SuggestedMatch.objects.create(bondmaker=self.bondmaker, user=self.viewer, suggested_user=self.suggested)
        UserVerificationStatus.objects.create(user=self.suggested)
        UserVerificationStatus.objects.filter(user=self.suggested).update(verified_badge=True)
        self.client.force_authenticate(user=self.viewer)

    def _get(self, user):
        return self.client.get(reverse("seeker-public-profile", args=[user.id]))

    def test_public_and_suggested_profiles_are_viewable_without_contact_details(self):
        for user in (self.public, self.suggested):
            response = self._get(user)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data["id"], user.id)
            self.assertNotIn("email", response.data)
            self.assertNotIn("phone_number", response.data)
        self.assertIs(self._get(self.suggested).data["is_verified"], True)
        self.assertIs(self._get(self.public).data["is_verified"], False)

    def test_everyone_else_is_not_found(self):
        for user in (self.hidden, self.bondmaker, self.viewer):
            self.assertEqual(self._get(user).status_code, status.HTTP_404_NOT_FOUND)

    def test_suggestion_list_carries_verified_flag(self):
        response = self.client.get(reverse("suggested-match"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        person = response.data["results"][0]["suggested_user"]
        self.assertEqual(person["id"], self.suggested.id)
        self.assertIs(person["verified"], True)

    def _standing(self, user):
        data = self._get(user).data
        return data["is_public"], data["request_status"], data["suggestion_id"]

    def test_where_i_stand_with_the_person(self):
        suggestion = SuggestedMatch.objects.get()
        self.assertEqual(self._standing(self.public), (True, None, None))
        self.assertEqual(self._standing(self.suggested), (False, None, suggestion.id))
        SuggestedMatch.objects.update(status="passed")
        self.assertEqual(self._standing(self.suggested), (False, None, None))

    def test_request_status_follows_the_like(self):
        wallet_service.credit(self.viewer, match_service.LIKE_COST, kind="test_credit", idempotency_key="test:like")
        liked = self.client.post(
            reverse("user-interaction"), {"target_user": self.public.id, "interaction_type": "like"}, format="json"
        )
        self.assertEqual(liked.status_code, 201, liked.data)
        self.assertEqual(self._standing(self.public)[1], "pending")

        match_service.accept_match_request(MatchRequest.objects.get().id)
        self.assertEqual(self._standing(self.public)[1], "matched")
        # The other side of the match sees it too
        Visibility.objects.create(
            owner=self.viewer, bondmaker=self.bondmaker, visibility="public", status="approved",
            expires_at=timezone.now() + timedelta(days=10),
        )
        self.client.force_authenticate(self.public)
        self.assertEqual(self._standing(self.viewer)[1], "matched")

    def test_a_declined_like_can_be_sent_again(self):
        wallet_service.credit(self.viewer, match_service.LIKE_COST, kind="test_credit", idempotency_key="test:like")
        match_service.create_match_request(
            requester=self.viewer, bondmaker=self.bondmaker, target_user=self.public, coins=1
        )
        match_service.reject_match_request(MatchRequest.objects.get().id)
        self.assertIsNone(self._standing(self.public)[1])

    def test_report_a_seeker(self):
        def report(user):
            return self.client.post(reverse("report-seeker", args=[user.id]), {"reason": "harassment"}, format="json")

        self.assertEqual(report(self.public).status_code, 201)
        self.assertEqual(report(self.public).status_code, 200)
        self.assertEqual(Report.objects.get().reported_user, self.public)
        self.assertEqual(report(self.bondmaker).status_code, 404)
        self.assertEqual(report(self.viewer).status_code, 400)


@override_settings(**TEST_OVERRIDES)
class BondmakerViewsSeekerTests(APITestCase):
    """A bondmaker opening a seeker from Explore, their requests or their queue."""

    def setUp(self):
        later = timezone.now() + timedelta(days=2)
        self.me = User.objects.create_user(
            email="me@example.com", password="Pass123!", name="Me", is_matchmaker=True, country="Ghana"
        )
        self.other_bm = User.objects.create_user(
            email="other@example.com", password="Pass123!", name="Other", is_matchmaker=True, country="Ghana"
        )
        self.private_here = User.objects.create_user(
            email="ph@example.com", password="Pass123!", name="Ama", country="Ghana", city="Accra"
        )
        self.private_abroad = User.objects.create_user(
            email="pa@example.com", password="Pass123!", name="Ola", country="Nigeria"
        )
        self.requester = User.objects.create_user(
            email="rq@example.com", password="Pass123!", name="Kofi", country="Nigeria"
        )
        Visibility.objects.create(
            owner=self.private_here, bondmaker=self.other_bm, visibility="private", status="approved", expires_at=later
        )
        Visibility.objects.create(
            owner=self.private_abroad, bondmaker=self.other_bm, visibility="private", status="approved",
            expires_at=later,
        )
        # Asked to be visible through me, not answered yet
        Visibility.objects.create(owner=self.requester, bondmaker=self.me, visibility="public", status="pending")
        self.client.force_authenticate(user=self.me)

    def _get(self, user):
        return self.client.get(reverse("seeker-public-profile", args=[user.id]))

    def test_sees_private_seekers_in_their_country_with_who_they_are_live_through(self):
        response = self._get(self.private_here)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["city"], "Accra")
        self.assertEqual(response.data["live_via"]["bondmaker"]["id"], self.other_bm.id)
        self.assertEqual(response.data["live_via"]["visibility"], "private")
        self.assertIsNotNone(response.data["live_via"]["expires_at"])
        self.assertIs(response.data["is_my_client"], False)
        self.assertNotIn("email", response.data)

    def test_sees_people_who_asked_them_but_not_private_seekers_abroad(self):
        response = self._get(self.requester)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["live_via"])
        self.assertEqual(self._get(self.private_abroad).status_code, status.HTTP_404_NOT_FOUND)
