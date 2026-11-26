"""
Google and Apple sign-in through Firebase Auth.

Firebase token checking is mocked at dating.integrations.firebase; everything
after it (account matching, the 18+ step, bans, linking) runs for real.
"""

import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from dating.integrations.firebase import FirebaseUnavailable
from dating.models import SocialAccount

from .base import TEST_OVERRIDES

User = get_user_model()

VERIFY = "dating.integrations.firebase.verify_sign_in_token"


def claims(provider="google.com", sub="g-123", email="person@example.com", verified=True, name="Person"):
    return {
        "uid": f"firebase-{sub}",
        "email": email,
        "email_verified": verified,
        "name": name,
        "firebase": {"sign_in_provider": provider, "identities": {provider: [sub], "email": [email]}},
    }


@override_settings(**TEST_OVERRIDES, RATELIMIT_ENABLE=False)
class SocialSignInTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.url = reverse("social-login")

    def sign_in(self, token_claims):
        with patch(VERIFY, return_value=token_claims):
            return self.client.post(self.url, {"firebase_token": "token"}, format="json")

    def test_new_google_user_gets_an_inactive_account_and_the_age_step(self):
        response = self.sign_in(claims())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_new_user"])
        self.assertTrue(response.data["requires_age_verification"])
        user = User.objects.get(email="person@example.com")
        self.assertFalse(user.is_active)
        self.assertFalse(user.has_usable_password())
        self.assertTrue(SocialAccount.objects.filter(user=user, provider="google", provider_user_id="g-123").exists())

        # The registration token finishes signup through the normal 18+ check
        age = self.client.post(
            reverse("verify-age"),
            {"registration_token": response.data["registration_token"], "date_of_birth": "1995-01-01"},
            format="json",
        )
        self.assertEqual(age.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

    def test_apple_name_from_the_app_fills_a_new_account_only(self):
        # Apple's token carries no name; the app sends the one Apple shared once
        with patch(VERIFY, return_value=claims("apple.com", "a-1", "relay@privaterelay.appleid.com", name="")):
            self.client.post(self.url, {"firebase_token": "token", "name": "Ada Lovelace"}, format="json")
        user = User.objects.get(email="relay@privaterelay.appleid.com")
        self.assertEqual(user.name, "Ada Lovelace")

        user.name = "Ada L"
        user.save(update_fields=["name"])
        with patch(VERIFY, return_value=claims("apple.com", "a-1", "relay@privaterelay.appleid.com", name="")):
            self.client.post(self.url, {"firebase_token": "token", "name": "Someone Else"}, format="json")
        user.refresh_from_db()
        self.assertEqual(user.name, "Ada L")

    def test_underage_social_signup_is_refused_at_the_age_step(self):
        response = self.sign_in(claims())
        under = date.today().replace(year=date.today().year - 16)
        age = self.client.post(
            reverse("verify-age"),
            {"registration_token": response.data["registration_token"], "date_of_birth": str(under)},
            format="json",
        )
        self.assertEqual(age.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.get(email="person@example.com").is_active)

    def test_returning_user_is_found_by_provider_id_not_email(self):
        self.sign_in(claims())
        user = User.objects.get(email="person@example.com")
        user.date_of_birth = date(1990, 1, 1)
        user.is_active = True
        user.save()
        # Same Google account, different email on the token: still the same person
        response = self.sign_in(claims(email="renamed@example.com"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_new_user"])
        self.assertFalse(response.data["requires_age_verification"])
        self.assertEqual(response.data["user"]["id"], user.pk)
        self.assertIn("onboarding", response.data)
        self.assertIn("access", response.data["tokens"])

    def test_verified_email_joins_an_existing_password_account(self):
        existing = User.objects.create_user(email="person@example.com", password="Secure123!", name="Existing")
        existing.date_of_birth = date(1990, 1, 1)
        existing.save()
        response = self.sign_in(claims(email="PERSON@example.com"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["user"]["id"], existing.pk)
        self.assertTrue(SocialAccount.objects.filter(user=existing, provider="google").exists())

    def test_unverified_email_never_joins_an_existing_account(self):
        User.objects.create_user(email="person@example.com", password="Secure123!", name="Victim")
        response = self.sign_in(claims(verified=False))
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "account_exists")
        self.assertFalse(SocialAccount.objects.exists())

    def test_apple_sign_in(self):
        response = self.sign_in(claims(provider="apple.com", sub="a-1", email="abc@privaterelay.appleid.com"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(SocialAccount.objects.filter(provider="apple", provider_user_id="a-1").exists())

    def test_token_from_another_project_or_forged_is_refused(self):
        response = self.sign_in(None)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["code"], "social_token_invalid")
        self.assertFalse(User.objects.exists())

    def test_password_provider_tokens_are_refused(self):
        response = self.sign_in(claims(provider="password"))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "social_provider_unsupported")

    def test_missing_email_on_a_new_account(self):
        response = self.sign_in(claims(email=None))
        self.assertEqual(response.data["code"], "email_required")

    def test_banned_user_is_refused(self):
        self.sign_in(claims())
        User.objects.filter(email="person@example.com").update(status="banned", status_reason="Spam")
        response = self.sign_in(claims())
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_firebase_outage_is_a_503_not_a_500(self):
        with patch(VERIFY, side_effect=FirebaseUnavailable):
            response = self.client.post(self.url, {"firebase_token": "token"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    def test_old_direct_google_endpoints_are_gone(self):
        self.assertEqual(self.client.post("/api/v1/oauth/google/", {}, format="json").status_code, status.HTTP_404_NOT_FOUND)


@override_settings(**TEST_OVERRIDES, RATELIMIT_ENABLE=False)
class LinkedAccountTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="existing_user@example.com", password="SecurePassword123!", name="Existing User")
        self.client.force_authenticate(user=self.user)
        self.link_url = reverse("oauth-link-account")
        self.list_url = reverse("social-accounts-list")

    def link(self, token_claims):
        with patch(VERIFY, return_value=token_claims):
            return self.client.post(self.link_url, {"firebase_token": "token"}, format="json")

    def test_link_google(self):
        response = self.link(claims(email="existing_user@gmail.com"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["social_account"]["provider"], "google")
        self.assertNotIn("provider_user_id", response.data["social_account"])

    def test_cannot_take_a_google_account_linked_to_someone_else(self):
        other = User.objects.create_user(email="other@example.com", password="Other123!x", name="Other")
        SocialAccount.objects.create(user=other, provider="google", provider_user_id="g-123", is_active=True)
        response = self.link(claims())
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(SocialAccount.objects.get(provider_user_id="g-123").user, other)

    def test_list_and_unlink(self):
        self.link(claims())
        listed = self.client.get(self.list_url)
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listed.data["social_accounts"]), 1)
        self.assertTrue(listed.data["has_password"])
        self.assertEqual(self.client.delete(reverse("oauth-unlink-account", args=["google"])).status_code, status.HTTP_200_OK)
        self.assertFalse(SocialAccount.objects.get(provider_user_id="g-123").is_active)

    def test_cannot_unlink_the_only_way_to_sign_in(self):
        self.user.set_unusable_password()
        self.user.save()
        self.link(claims())
        response = self.client.delete(reverse("oauth-unlink-account", args=["google"]))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "last_sign_in_method")


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class AppleWebCallbackTests(TestCase):
    """Android's Apple sign-in: Apple posts here and the page hands the token to the app."""

    url = "/api/v1/oauth/apple/callback/"

    def test_forwards_the_token_state_and_first_sign_in_name_to_the_app(self):
        response = self.client.post(self.url, {
            "id_token": "header.payload.sig",
            "state": "abc123",
            "code": "one-time-code",
            "user": json.dumps({"name": {"firstName": "Ada", "lastName": "Obi"}}),
        })
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("bondah://apple-auth?id_token=header.payload.sig&amp;state=abc123&amp;name=Ada+Obi", body)
        self.assertNotIn("one-time-code", body)
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_a_missing_token_sends_an_error_back(self):
        body = self.client.post(self.url, {"state": "abc123"}).content.decode()
        self.assertIn("error=invalid_response", body)
        self.assertNotIn("id_token=", body)

    def test_apple_errors_pass_through_and_markup_is_escaped(self):
        body = self.client.post(self.url, {"error": "user_cancelled_authorize", "state": "<script>"}).content.decode()
        self.assertIn("error=user_cancelled_authorize", body)
        self.assertNotIn("<script>\"", body)
        self.assertIn("state=%3Cscript%3E", body)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
