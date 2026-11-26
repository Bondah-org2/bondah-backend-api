"""
The seeker's own profile (auth/profile/): the verified badge it reports and
the cached copy staying fresh when verification changes.
"""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from dating.models import UserVerificationStatus
from dating.tests.base import TEST_OVERRIDES

User = get_user_model()
PROFILE = "user-profile"


@override_settings(**TEST_OVERRIDES)
class ProfileVerifiedTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="ada@example.com", password="secret-pass", name="Ada")
        self.client.force_authenticate(user=self.user)

    def fetch(self):
        return self.client.get(reverse(PROFILE)).data["user"]

    def test_unverified_without_a_status_row(self):
        self.assertIs(self.fetch()["is_verified"], False)

    def test_verified_badge_shows_and_refreshes_the_cached_profile(self):
        self.assertIs(self.fetch()["is_verified"], False)  # now cached

        UserVerificationStatus.objects.create(user=self.user, verified_badge=True)

        self.assertIs(self.fetch()["is_verified"], True)

    def test_is_verified_cannot_be_set_by_the_client(self):
        self.client.patch(reverse(PROFILE), {"is_verified": True}, format="json")
        self.assertIs(self.fetch()["is_verified"], False)
