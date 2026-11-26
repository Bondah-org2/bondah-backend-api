from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from dating.models import SuggestedMatch, UserVerificationStatus, Visibility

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
