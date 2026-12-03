import time

from dating.models import PasswordResetOTP, PasswordResetPurpose
from dating.services import auth_service
from datetime import timedelta
from django.core.cache import cache
from django.utils import timezone
from dating.models import EmailVerification
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from django.test.utils import override_settings
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken, BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken
from .base import TEST_OVERRIDES

User = get_user_model()


# -----------------------------------
# Email OTP Registration Flow Tests
# -----------------------------------
@override_settings(**TEST_OVERRIDES)
class EmailOTPFlowTests(APITestCase):
    """Tests for OTP registration flow."""

    def setUp(self):
        self.request_otp_url = reverse("request-email-otp")
        self.verify_otp_url = reverse("verify-email-otp")
        self.resend_otp_url = reverse("resend-email-otp")
        self.email = "otp_test_user@example.com"
    
    @patch("dating.tasks.send_otp_email.delay")
    def test_request_otp_success(self, mock_email):
        """OTP is created and email task is triggered."""
        # The email is queued once the code is saved
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.request_otp_url, {"email": self.email}, format="json"
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            EmailVerification.objects.filter(email=self.email).exists()
        )
        mock_email.assert_called_once()

    @patch("dating.tasks.send_otp_email.delay")
    def test_verify_correct_otp_success(self, mock_email):
        """Correct OTP within expiry window is accepted."""
        self.client.post(
            self.request_otp_url, {"email": self.email}, format="json"
        )
        verification = EmailVerification.objects.filter(
            email=self.email, is_used=False
        ).latest("created_at")

        response = self.client.post(
            self.verify_otp_url,
            {"otp_code": verification.otp_code, "email": self.email},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch("dating.tasks.send_otp_email.delay")
    def test_verify_wrong_otp_fails(self, mock_email):
        """Wrong OTP returns error."""
        self.client.post(
            self.request_otp_url, {"email": self.email}, format="json"
        )
        response = self.client.post(
            self.verify_otp_url,
            {"otp_code": "000000", "email": self.email},
            format="json",
        )
        self.assertIn(response.status_code, [
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_404_NOT_FOUND
        ])

    @patch("dating.tasks.send_otp_email.delay")
    def test_verify_expired_otp_fails(self, mock_email):
        """Expired OTP is rejected."""
        self.client.post(
            self.request_otp_url, {"email": self.email}, format="json"
        )
        # Force expiry
        EmailVerification.objects.filter(email=self.email).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        verification = EmailVerification.objects.filter(
            email=self.email, is_used=False
        ).latest("created_at")

        response = self.client.post(
            self.verify_otp_url,
            {"otp_code": verification.otp_code, "email": self.email},
            format="json",
        )
        self.assertIn(response.status_code, [
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_410_GONE
        ])

    @patch("dating.tasks.send_otp_email.delay")
    def test_resend_otp_invalidates_old_otp(self, mock_email):
        """Resending OTP marks other OTPs as used."""
        # First OTP request
        first_response = self.client.post(
            self.request_otp_url, {"email": self.email}, format="json"
        )
        registration_token = first_response.data.get("registration_token")

        # Create a second older OTP for same email to verify it gets invalidated
        old_verification = EmailVerification.objects.filter(
            email=self.email, is_used=False
        ).latest("created_at")

        # Resend using registration_token
        self.client.post(
            self.resend_otp_url,
            {"registration_token": registration_token},
            format="json"
        )

        # The old OTP (excluded from the new one) should now be used
        # A new OTP was generated — old ones for the same email are marked used
        remaining_unused = EmailVerification.objects.filter(
            email=self.email, is_used=False
        ).count()
        # Only one active OTP should remain
        self.assertEqual(remaining_unused, 1)


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────
def _old_access_token(user, seconds_ago=5):
    """An access token issued a few seconds ago (token iat is whole seconds)."""
    access = RefreshToken.for_user(user).access_token
    access["iat"] = int(time.time()) - seconds_ago
    return str(access)


def _old_refresh_token(user, seconds_ago=5):
    refresh = RefreshToken.for_user(user)
    refresh["iat"] = int(time.time()) - seconds_ago
    return str(refresh)


# ─────────────────────────────────────────────
# Sign-in: email case and growing delays
# ─────────────────────────────────────────────
@override_settings(**TEST_OVERRIDES, RATELIMIT_ENABLE=False)
class LoginSecurityTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="Mixed.Case@Example.com", password="RightPass123!", name="Case User")
        self.url = reverse("user-login")

    def login(self, email, password):
        return self.client.post(self.url, {"email": email, "password": password}, format="json")

    def test_email_is_stored_lowercase(self):
        self.assertEqual(self.user.email, "mixed.case@example.com")

    def test_login_ignores_email_case(self):
        response = self.login("MIXED.case@EXAMPLE.com", "RightPass123!")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_wrong_passwords_slow_the_account_down(self):
        for _ in range(auth_service.FREE_ATTEMPTS):
            self.assertEqual(self.login(self.user.email, "Wrong123!").status_code, status.HTTP_400_BAD_REQUEST)
        # The next wrong try starts a wait
        self.assertEqual(self.login(self.user.email, "Wrong123!").status_code, status.HTTP_400_BAD_REQUEST)
        delayed = self.login(self.user.email, "RightPass123!")
        self.assertEqual(delayed.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(delayed.data["code"], "sign_in_delayed")
        self.assertIn("Retry-After", delayed)

    def test_waits_grow_and_success_clears_them(self):
        for _ in range(auth_service.FREE_ATTEMPTS + 3):
            auth_service.record_failure("login", self.user.email)
        self.assertGreaterEqual(auth_service.sign_in_wait("login", self.user.email), 3)
        # Once the wait is over the right password works and the count resets
        with patch("dating.services.auth_service._clock", return_value=time.time() + 60):
            self.assertEqual(self.login(self.user.email, "RightPass123!").status_code, status.HTTP_200_OK)
        self.assertEqual(auth_service.sign_in_wait("login", self.user.email), 0)

    def test_unknown_email_is_slowed_down_the_same_way(self):
        for _ in range(auth_service.FREE_ATTEMPTS + 1):
            self.login("nobody@example.com", "Wrong123!")
        self.assertEqual(self.login("nobody@example.com", "Wrong123!").status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_delay_never_exceeds_the_cap(self):
        for _ in range(60):
            auth_service.record_failure("login", self.user.email)
        self.assertLessEqual(auth_service.sign_in_wait("login", self.user.email), auth_service.MAX_DELAY_SECONDS)


# ─────────────────────────────────────────────
# Password Reset Flow Tests
# ─────────────────────────────────────────────
@override_settings(**TEST_OVERRIDES)
class PasswordResetFlowTests(APITestCase):
    """Tests for full password reset journey."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            email="reset_user@example.com",
            password="OldPassword123!",
            name="Reset User",
        )
        self.reset_url = reverse("password-reset")
        self.resend_url = reverse("password-reset-resend")
        self.verify_url = reverse("password-reset-verify")
        self.confirm_url = reverse("password-reset-confirm")
        self.login_url = reverse("user-login")

    def request_code(self, email=None, url=None, **extra):
        with patch("dating.tasks.send_password_reset_email.delay") as mock_email, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url or self.reset_url, {"email": email or self.user.email, **extra}, format="json")
        return response, mock_email

    def latest_code(self):
        return PasswordResetOTP.objects.filter(email=self.user.email, is_used=False).latest("created_at")

    def verify(self, otp, email=None):
        return self.client.post(self.verify_url, {"otp": otp, "email": email or self.user.email}, format="json")

    def confirm(self, token, password="NewPassword456!"):
        return self.client.post(
            self.confirm_url,
            {"reset_token": token, "new_password": password, "new_password_confirm": password},
            format="json",
        )

    def test_request_reset_existing_email_sends_code(self):
        response, mock_email = self.request_code()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_email.assert_called_once()

    def test_request_reset_unknown_email_gives_same_answer(self):
        known, _ = self.request_code()
        unknown, mock_email = self.request_code("nobody@example.com")
        self.assertEqual(unknown.status_code, status.HTTP_200_OK)
        self.assertEqual(unknown.data, known.data)
        mock_email.assert_not_called()

    def test_request_ignores_email_case(self):
        _, mock_email = self.request_code("Reset_User@EXAMPLE.com")
        mock_email.assert_called_once()

    def test_client_cannot_choose_the_purpose(self):
        self.request_code(purpose=PasswordResetPurpose.LOGIN_INFO_CHANGE)
        self.assertEqual(self.latest_code().purpose, PasswordResetPurpose.PASSWORD_RESET)

    def test_codes_are_not_resent_within_a_minute(self):
        self.request_code()
        second, mock_email = self.request_code()
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        mock_email.assert_not_called()

    def test_email_queue_down_still_answers(self):
        with patch("dating.tasks.send_password_reset_email.delay", side_effect=RuntimeError("broker down")), \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.reset_url, {"email": self.user.email}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_resend_endpoint_sends_a_new_code(self):
        response, mock_email = self.request_code(url=self.resend_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_email.assert_called_once()

    def test_wrong_otp_rejected(self):
        self.request_code()
        response = self.verify("000000" if self.latest_code().otp != "000000" else "111111")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "code_invalid")

    def test_verify_needs_the_email(self):
        self.request_code()
        response = self.client.post(self.verify_url, {"otp": self.latest_code().otp}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_code_stops_working_after_five_wrong_tries(self):
        self.request_code()
        code = self.latest_code().otp
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(PasswordResetOTP.MAX_ATTEMPTS):
            self.verify(wrong)
        response = self.verify(code)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "code_locked")

    def test_expired_code_rejected(self):
        self.request_code()
        record = self.latest_code()
        PasswordResetOTP.objects.filter(pk=record.pk).update(created_at=timezone.now() - timedelta(minutes=11))
        self.assertEqual(self.verify(record.otp).status_code, status.HTTP_400_BAD_REQUEST)

    def test_full_reset_flow_and_old_password_invalidated(self):
        """Full flow: request → verify OTP → confirm → old password no longer works."""
        self.request_code()
        verify_response = self.verify(self.latest_code().otp)
        self.assertEqual(verify_response.status_code, status.HTTP_200_OK)

        with patch("dating.tasks.send_security_notice_email.delay") as notice, self.captureOnCommitCallbacks(execute=True):
            confirm_response = self.confirm(verify_response.data["reset_token"])
        self.assertEqual(confirm_response.status_code, status.HTTP_200_OK)
        notice.assert_called_once()

        old_login = self.client.post(self.login_url, {"email": self.user.email, "password": "OldPassword123!"}, format="json")
        self.assertNotEqual(old_login.status_code, status.HTTP_200_OK)
        new_login = self.client.post(self.login_url, {"email": self.user.email, "password": "NewPassword456!"}, format="json")
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

    def test_reset_token_works_once(self):
        self.request_code()
        token = self.verify(self.latest_code().otp).data["reset_token"]
        self.assertEqual(self.confirm(token).status_code, status.HTTP_200_OK)
        again = self.confirm(token, "Another789!")
        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(again.data["code"], "reset_expired")

    def test_reset_token_expires(self):
        self.request_code()
        token = self.verify(self.latest_code().otp).data["reset_token"]
        PasswordResetOTP.objects.filter(reset_token=token).update(verified_at=timezone.now() - timedelta(minutes=16))
        response = self.confirm(token)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "reset_expired")

    def test_weak_password_rejected_with_signup_rules(self):
        self.request_code()
        token = self.verify(self.latest_code().otp).data["reset_token"]
        response = self.confirm(token, "alllowercase1!")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "password_weak")

    def test_reset_signs_out_every_device(self):
        access = _old_access_token(self.user)
        refresh = RefreshToken.for_user(self.user)
        self.request_code()
        token = self.verify(self.latest_code().otp).data["reset_token"]
        self.confirm(token)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        self.assertEqual(self.client.get(reverse("social-accounts-list")).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials()
        for outstanding in OutstandingToken.objects.filter(user=self.user):
            self.assertTrue(BlacklistedToken.objects.filter(token=outstanding).exists())
        refreshed = self.client.post(reverse("token-refresh"), {"refresh_token": str(refresh)}, format="json")
        self.assertEqual(refreshed.status_code, status.HTTP_401_UNAUTHORIZED)


# ─────────────────────────────────────────────
# Change password and email (signed in)
# ─────────────────────────────────────────────
@override_settings(**TEST_OVERRIDES)
class ChangePasswordTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="changer@example.com", password="CurrentPass123!", name="Changer")
        self.client.force_authenticate(user=self.user)
        self.url = reverse("change-password")

    def change(self, current="CurrentPass123!", new="BrandNew456!", confirm=None):
        with patch("dating.tasks.send_security_notice_email.delay") as notice, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.url,
                {"current_password": current, "new_password": new, "new_password_confirm": confirm or new},
                format="json",
            )
        return response, notice

    def test_change_password_returns_fresh_tokens_and_signs_out_others(self):
        other_device = _old_access_token(self.user)
        response, notice = self.change()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        notice.assert_called_once()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("BrandNew456!"))

        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {other_device}")
        self.assertEqual(self.client.get(reverse("social-accounts-list")).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['tokens']['access']}")
        self.assertEqual(self.client.get(reverse("social-accounts-list")).status_code, status.HTTP_200_OK)

    def test_wrong_current_password(self):
        response, notice = self.change(current="Nope123!")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "current_password_wrong")
        notice.assert_not_called()

    def test_current_password_guessing_is_slowed_down(self):
        for _ in range(auth_service.FREE_ATTEMPTS + 1):
            self.change(current="Nope123!")
        response, _ = self.change()
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_signup_rules_apply(self):
        response, _ = self.change(new="password")
        self.assertEqual(response.data["code"], "password_weak")

    def test_mismatched_confirmation(self):
        response, _ = self.change(confirm="Different456!")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_new_password_must_differ(self):
        response, _ = self.change(new="CurrentPass123!")
        self.assertEqual(response.data["code"], "password_unchanged")

    def test_google_only_account_is_sent_to_forgot_password(self):
        self.user.set_unusable_password()
        self.user.save()
        response, _ = self.change()
        self.assertEqual(response.data["code"], "no_password")


@override_settings(**TEST_OVERRIDES)
class ChangeEmailTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="login_info_user@example.com", password="CurrentPassword123!", name="Login Info User")
        self.client.force_authenticate(user=self.user)
        self.change_url = reverse("change-email")
        self.verify_url = reverse("two-step-verify")
        self.resend_url = reverse("two-step-resend")

    def request_change(self, new_email="New@Example.com", password="CurrentPassword123!"):
        with patch("dating.tasks.send_otp_email.delay") as code_mail, \
                patch("dating.tasks.send_security_notice_email.delay") as notice, \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.change_url, {"current_password": password, "new_email": new_email}, format="json")
        return response, code_mail, notice

    def code_for(self, email="new@example.com", user=None):
        return PasswordResetOTP.objects.filter(
            email=email, user=user or self.user, purpose=PasswordResetPurpose.LOGIN_INFO_CHANGE, is_used=False
        ).latest("created_at")

    def test_wrong_current_password_rejected(self):
        response, _, _ = self.request_change(password="WrongPassword!")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_taken_email_rejected_whatever_the_case(self):
        User.objects.create_user(email="taken@example.com", password="Whatever123!", name="Other")
        response, _, _ = self.request_change("TAKEN@example.com")
        self.assertEqual(response.data["code"], "email_taken")

    def test_request_stages_pending_email_and_notifies_both_addresses(self):
        response, code_mail, notice = self.request_change()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        code_mail.assert_called_once()
        self.assertEqual(code_mail.call_args.args[0], "new@example.com")
        notice.assert_called_once()
        self.assertEqual(notice.call_args.args[0], "login_info_user@example.com")
        self.user.refresh_from_db()
        self.assertEqual(self.user.pending_email, "new@example.com")
        self.assertEqual(self.user.email, "login_info_user@example.com")

    def test_verify_commits_the_new_email(self):
        self.request_change()
        with patch("dating.tasks.send_security_notice_email.delay") as notice, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.verify_url, {"otp": self.code_for().otp}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], "new@example.com")
        notice.assert_called_once_with("login_info_user@example.com", "email_changed", user_name="Login Info User", other_email="n***@example.com")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertIsNone(self.user.pending_email)

    def test_username_follows_the_email_so_the_old_address_is_free(self):
        self.user.username = self.user.email
        self.user.save()
        self.request_change()
        self.client.post(self.verify_url, {"otp": self.code_for().otp}, format="json")
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "new@example.com")
        User.objects.create_user(email="login_info_user@example.com", username="login_info_user@example.com", password="Whatever123!")

    def test_wrong_code_rejected_and_capped(self):
        self.request_change()
        code = self.code_for().otp
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(PasswordResetOTP.MAX_ATTEMPTS):
            self.assertEqual(self.client.post(self.verify_url, {"otp": wrong}, format="json").status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.post(self.verify_url, {"otp": code}, format="json")
        self.assertEqual(response.data["code"], "code_locked")
        self.user.refresh_from_db()
        self.assertEqual(self.user.pending_email, "new@example.com")

    def test_verify_without_pending_email_rejected(self):
        response = self.client.post(self.verify_url, {"otp": "123456"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_two_people_can_ask_for_the_same_address_first_to_confirm_wins(self):
        other = User.objects.create_user(email="other@example.com", password="OtherPass123!", name="Other")
        self.request_change()
        self.client.force_authenticate(user=other)
        response, _, _ = self.request_change(password="OtherPass123!")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        other_code = self.code_for(user=other).otp
        # Each person's code is their own
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.post(self.verify_url, {"otp": self.code_for().otp}, format="json").status_code, status.HTTP_200_OK)
        self.client.force_authenticate(user=other)
        late = self.client.post(self.verify_url, {"otp": other_code}, format="json")
        self.assertEqual(late.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(late.data["code"], "email_taken")

    def test_resend_replaces_the_code_after_the_cooldown(self):
        self.request_change()
        first = self.code_for()
        too_soon = self.client.post(self.resend_url, format="json")
        self.assertEqual(too_soon.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        PasswordResetOTP.objects.filter(pk=first.pk).update(created_at=timezone.now() - timedelta(minutes=2))
        with patch("dating.tasks.send_otp_email.delay"), self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(self.resend_url, format="json").status_code, status.HTTP_200_OK)
        first.refresh_from_db()
        self.assertTrue(first.is_used)

    def test_codes_do_not_cross_purposes(self):
        """An email-change code cannot reset a password, and the reverse."""
        self.request_change()
        change_code = self.code_for().otp
        with patch("dating.tasks.send_password_reset_email.delay"), self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("password-reset"), {"email": self.user.email}, format="json")
        reset_code = PasswordResetOTP.objects.filter(
            email=self.user.email, purpose=PasswordResetPurpose.PASSWORD_RESET, is_used=False
        ).latest("created_at").otp

        if change_code != reset_code:
            cross = self.client.post(reverse("password-reset-verify"), {"otp": change_code, "email": self.user.email}, format="json")
            self.assertEqual(cross.status_code, status.HTTP_400_BAD_REQUEST)
            cross = self.client.post(self.verify_url, {"otp": reset_code}, format="json")
            self.assertEqual(cross.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.post(self.verify_url, {"otp": change_code}, format="json").status_code, status.HTTP_200_OK)

    def test_old_combined_endpoint_still_works(self):
        with patch("dating.tasks.send_otp_email.delay"), patch("dating.tasks.send_security_notice_email.delay"), \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("change-login-info"),
                {"current_password": "CurrentPassword123!", "new_email": "combined@example.com"},
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["requires_verification"])



# ─────────────────────────────────────────────
# Date of birth and age Validation
# ─────────────────────────────────────────────
@override_settings(**TEST_OVERRIDES)
class VerifyAgeViewTests(APITestCase):
    """Tests for the POST /auth/verify-age/ endpoint."""

    def setUp(self):
        self.url = reverse("verify-age")
        self.user = User.objects.create_user(
            email="ageverify@example.com",
            password="TestPass123!",
            name="Age Test User",
            is_active=False,
        )
        self.verification = EmailVerification.objects.create(
            user=self.user,
            email=self.user.email,
            otp_code="123456",
            is_verified=True,
            is_used=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.valid_token = str(self.verification.registration_token)

    def test_success(self):
        """Valid token and adult DOB returns 200 and activates user."""
        response = self.client.post(
            self.url,
            {"registration_token": self.valid_token, "date_of_birth": "1995-06-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["message"], "Updated successfully")

        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertIsNotNone(self.user.date_of_birth)

    def test_underage_rejected(self):
        """DOB less than 18 years ago returns 400."""
        from datetime import date
        underage_dob = date.today().replace(year=date.today().year - 17)
        response = self.client.post(
            self.url,
            {"registration_token": self.valid_token, "date_of_birth": str(underage_dob)},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_token(self):
        """A token that doesn't match any verified EmailVerification returns 400."""
        import uuid
        response = self.client.post(
            self.url,
            {"registration_token": str(uuid.uuid4()), "date_of_birth": "1990-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unverified_token_rejected(self):
        """Token from an unverified (is_verified=False) record returns 400."""
        unverified = EmailVerification.objects.create(
            user=self.user,
            email=self.user.email,
            otp_code="654321",
            is_verified=False,
            is_used=False,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        response = self.client.post(
            self.url,
            {"registration_token": str(unverified.registration_token), "date_of_birth": "1990-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_date_of_birth(self):
        """Omitting date_of_birth returns 400."""
        response = self.client.post(
            self.url,
            {"registration_token": self.valid_token},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_registration_token(self):
        """Omitting registration_token returns 400."""
        response = self.client.post(
            self.url,
            {"date_of_birth": "1990-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_date_format(self):
        """Malformed date_of_birth returns 400."""
        response = self.client.post(
            self.url,
            {"registration_token": self.valid_token, "date_of_birth": "not-a-date"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_exactly_18_accepted(self):
        """A user who turns exactly 18 today is accepted."""
        from django.utils import timezone
        today = timezone.localdate()  # the server's day, not this computer's
        exactly_18 = today.replace(year=today.year - 18)
        response = self.client.post(
            self.url,
            {"registration_token": self.valid_token, "date_of_birth": str(exactly_18)},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
