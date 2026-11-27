"""Email signup: codes, waits, locks, account creation and the 18+ step."""

from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from dating.models import EmailVerification
from dating.services import registration_service

from .base import TEST_OVERRIDES

User = get_user_model()

STRONG = "Bondah#2026"


def _adult_dob():
    today = date.today()
    return date(today.year - 25, 1, 15).isoformat()


@override_settings(**TEST_OVERRIDES, RATELIMIT_ENABLE=False)
@patch("dating.tasks.send_otp_email.delay")
class RegistrationFlowTests(APITestCase):
    email = "new.person@example.com"

    def setUp(self):
        self.request_url = reverse("request-email-otp")
        self.verify_url = reverse("verify-email-otp")
        self.resend_url = reverse("resend-email-otp")
        self.confirm_url = reverse("confirm - signin")
        self.age_url = reverse("verify-age")
        self.login_url = reverse("user-login")

    # -------------------------------------------------------------- helpers

    def _request(self, email=None):
        return self.client.post(self.request_url, {"email": email or self.email}, format="json")

    def _live(self):
        return EmailVerification.objects.filter(email=self.email, is_used=False).latest("created_at")

    def _verify(self, code):
        return self.client.post(self.verify_url, {"email": self.email, "otp_code": code}, format="json")

    def _age_cooldown(self, verification=None):
        """Move the last send back past the resend wait."""
        past = timezone.now() - registration_service.RESEND_COOLDOWN - timedelta(seconds=1)
        qs = EmailVerification.objects.filter(pk=(verification or self._live()).pk)
        qs.update(last_sent_at=past, created_at=past)

    def _verified_token(self):
        token = self._request().data["registration_token"]
        self._verify(self._live().otp_code)
        return token

    # -------------------------------------------------------------- request

    def test_request_sends_code_once_after_commit(self, send):
        with self.captureOnCommitCallbacks(execute=True):
            response = self._request("New.Person@Example.com ")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["resend_in"], 30)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], self.email)

    def test_request_for_taken_email_is_409(self, send):
        User.objects.create_user(email=self.email, username=self.email, password=STRONG)
        response = self._request()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "email_taken")

    def test_second_request_inside_cooldown_waits(self, send):
        self._request()
        response = self._request()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data["code"], "resend_cooldown")
        self.assertGreater(response.data["retry_after"], 0)
        self.assertIn("Retry-After", response)

    def test_request_after_cooldown_replaces_old_code(self, send):
        first = self._request().data["registration_token"]
        self._age_cooldown()
        second = self._request().data["registration_token"]
        self.assertNotEqual(first, second)
        self.assertEqual(EmailVerification.objects.filter(email=self.email, is_used=False).count(), 1)

    def test_hourly_cap(self, send):
        self._request()
        live = self._live()
        EmailVerification.objects.filter(pk=live.pk).update(send_count=registration_service.MAX_SENDS_PER_HOUR)
        self._age_cooldown(live)
        EmailVerification.objects.filter(pk=live.pk).update(created_at=timezone.now() - timedelta(minutes=5))
        response = self._request()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data["code"], "too_many_codes")

    # --------------------------------------------------------------- verify

    def test_wrong_code_counts_down_then_locks(self, send):
        self._request()
        live = self._live()
        wrong = "000000" if live.otp_code != "000000" else "111111"
        for left in range(EmailVerification.MAX_ATTEMPTS - 1, 0, -1):
            response = self._verify(wrong)
            self.assertEqual(response.data["code"], "code_invalid")
            self.assertEqual(response.data["attempts_left"], left)
        response = self._verify(wrong)
        self.assertEqual(response.data["code"], "code_locked")
        self.assertGreater(response.data["retry_after"], 0)
        # The right code doesn't work once locked
        self.assertEqual(self._verify(live.otp_code).data["code"], "code_locked")

    def test_expired_code(self, send):
        self._request()
        EmailVerification.objects.filter(email=self.email).update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self._verify(self._live().otp_code)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "code_expired")

    def test_code_must_be_six_digits(self, send):
        self._request()
        self.assertEqual(self._verify("12ab56").status_code, 400)

    def test_code_verifies_only_once(self, send):
        self._request()
        code = self._live().otp_code
        self.assertEqual(self._verify(code).status_code, 200)
        self.assertEqual(self._verify(code).data["code"], "code_expired")

    # --------------------------------------------------------------- resend

    def test_resend_waits_then_rotates_and_unlocks(self, send):
        token = self._request().data["registration_token"]
        response = self.client.post(self.resend_url, {"registration_token": token}, format="json")
        self.assertEqual(response.data["code"], "resend_cooldown")

        live = self._live()
        old_code = live.otp_code
        EmailVerification.objects.filter(pk=live.pk).update(failed_attempts=EmailVerification.MAX_ATTEMPTS)
        self._age_cooldown(live)
        response = self.client.post(self.resend_url, {"registration_token": token}, format="json")
        self.assertEqual(response.status_code, 200)
        live.refresh_from_db()
        self.assertEqual(live.failed_attempts, 0)
        self.assertEqual(live.send_count, 2)
        self.assertEqual(response.data["registration_token"], token)
        if live.otp_code != old_code:
            self.assertEqual(self._verify(old_code).data["code"], "code_invalid")

    def test_resend_after_lock_waits_for_lock_cooldown(self, send):
        token = self._request().data["registration_token"]
        live = self._live()
        self._age_cooldown(live)
        EmailVerification.objects.filter(pk=live.pk).update(
            failed_attempts=EmailVerification.MAX_ATTEMPTS, last_failed_at=timezone.now()
        )
        response = self.client.post(self.resend_url, {"registration_token": token}, format="json")
        self.assertEqual(response.data["code"], "resend_cooldown")
        self.assertGreater(response.data["retry_after"], 30)

    def test_resend_with_unknown_token(self, send):
        response = self.client.post(
            self.resend_url, {"registration_token": "6f1c1f5e-1b7f-4c55-9d9f-2a3b4c5d6e7f"}, format="json"
        )
        self.assertEqual(response.data["code"], "session_expired")

    # -------------------------------------------------------------- confirm

    def test_confirm_creates_inactive_account(self, send):
        token = self._verified_token()
        response = self.client.post(
            self.confirm_url,
            {"registration_token": token, "password": STRONG, "password_confirm": STRONG},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertIn("access", response.data["tokens"])
        user = User.objects.get(email=self.email)
        self.assertFalse(user.is_active)
        # The public username is never the email; bondmakers choose one later
        self.assertIsNone(user.username)

    def test_confirm_rejects_weak_and_mismatched(self, send):
        token = self._verified_token()
        weak = self.client.post(
            self.confirm_url, {"registration_token": token, "password": "short", "password_confirm": "short"}, format="json"
        )
        self.assertEqual(weak.data["code"], "weak_password")
        mismatch = self.client.post(
            self.confirm_url,
            {"registration_token": token, "password": STRONG, "password_confirm": STRONG + "x"},
            format="json",
        )
        self.assertEqual(mismatch.data["code"], "password_mismatch")

    def test_confirm_needs_a_verified_code(self, send):
        token = self._request().data["registration_token"]
        response = self.client.post(
            self.confirm_url, {"registration_token": token, "password": STRONG, "password_confirm": STRONG}, format="json"
        )
        self.assertEqual(response.data["code"], "session_expired")

    def test_confirm_twice_creates_one_account(self, send):
        token = self._verified_token()
        body = {"registration_token": token, "password": STRONG, "password_confirm": STRONG}
        self.assertEqual(self.client.post(self.confirm_url, body, format="json").status_code, 201)
        self.assertEqual(self.client.post(self.confirm_url, body, format="json").data["code"], "session_expired")
        self.assertEqual(User.objects.filter(email=self.email).count(), 1)

    def test_confirm_when_email_was_taken_meanwhile(self, send):
        token = self._verified_token()
        User.objects.create_user(email=self.email, username="other", password=STRONG)
        response = self.client.post(
            self.confirm_url, {"registration_token": token, "password": STRONG, "password_confirm": STRONG}, format="json"
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "email_taken")

    # ------------------------------------------------------------- 18+ step

    def _confirmed_token(self):
        token = self._verified_token()
        self.client.post(
            self.confirm_url, {"registration_token": token, "password": STRONG, "password_confirm": STRONG}, format="json"
        )
        return token

    def test_age_gate_activates_and_returns_session_state(self, send):
        token = self._confirmed_token()
        response = self.client.post(self.age_url, {"registration_token": token, "date_of_birth": _adult_dob()}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["onboarding"]["next"], "choose_role")
        self.assertEqual(response.data["user"]["email"], self.email)
        self.assertNotIn("tokens", response.data)
        self.assertTrue(User.objects.get(email=self.email).is_active)

    def test_age_gate_retry_with_same_date_succeeds(self, send):
        token = self._confirmed_token()
        body = {"registration_token": token, "date_of_birth": _adult_dob()}
        self.client.post(self.age_url, body, format="json")
        self.assertEqual(self.client.post(self.age_url, body, format="json").status_code, 200)
        other = {"registration_token": token, "date_of_birth": "1990-02-02"}
        self.assertEqual(self.client.post(self.age_url, other, format="json").data["code"], "dob_already_set")

    def test_age_gate_rejects_minors_and_future_dates(self, send):
        token = self._confirmed_token()
        today = date.today()
        young = date(today.year - 17, today.month, 1).isoformat()
        self.assertEqual(
            self.client.post(self.age_url, {"registration_token": token, "date_of_birth": young}, format="json").data["code"],
            "too_young",
        )
        future = (today + timedelta(days=3)).isoformat()
        self.assertEqual(
            self.client.post(self.age_url, {"registration_token": token, "date_of_birth": future}, format="json").data["code"],
            "dob_invalid",
        )
        self.assertFalse(User.objects.get(email=self.email).is_active)

    # ---------------------------------------------------------------- login

    def test_login_before_age_gate_resumes_signup(self, send):
        token = self._confirmed_token()
        response = self.client.post(self.login_url, {"email": self.email, "password": STRONG}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["requires_age_verification"])
        self.assertEqual(response.data["registration_token"], token)
        self.assertIn("access", response.data["tokens"])

    def test_login_before_age_gate_with_wrong_password_fails(self, send):
        self._confirmed_token()
        response = self.client.post(self.login_url, {"email": self.email, "password": "Wrong#2026"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("registration_token", response.data)
