"""
Email signup, step by step:

1. request_code(email)        a 6-digit code is emailed; returns a registration token
2. verify_code(email, code)   wrong codes are counted; 5 lock the code
3. resend_code(token)         a fresh code on the same token, after a short wait
4. confirm(token, password)   creates the account, inactive until the 18+ step
5. complete_age_gate(token, date_of_birth)   activates the account

Every refusal is an AuthError with a stable `code` the app switches on, and
waits come back as `retry_after` seconds so the app can count down instead of
guessing. Codes are sent at most every RESEND_COOLDOWN and MAX_SENDS_PER_HOUR
times an hour per address, so the endpoints can't be used to flood an inbox.
"""

import hmac
import secrets
import string
from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from ..models import EmailVerification, User
from .auth_service import AuthError, normalize_email, password_problem

CODE_TTL = timedelta(minutes=10)
RESEND_COOLDOWN = timedelta(seconds=30)
# After the last allowed wrong code, a new one can be asked for after this
LOCK_COOLDOWN = timedelta(seconds=60)
MAX_SENDS_PER_HOUR = 5
MIN_AGE = 18

SESSION_EXPIRED = ("session_expired", "Your sign-up session has expired. Please enter your email again.")


def _new_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(6))


def _seconds_until(moment) -> int:
    return max(1, int((moment - timezone.now()).total_seconds() + 0.999))


def _sends_last_hour(email: str) -> int:
    since = timezone.now() - timedelta(hours=1)
    total = (
        EmailVerification.objects.filter(email=email, created_at__gte=since, user__isnull=True)
        .aggregate(total=Sum("send_count"))["total"]
    )
    return total or 0


def _hourly_cap_wait(email: str) -> int | None:
    if _sends_last_hour(email) < MAX_SENDS_PER_HOUR:
        return None
    oldest = (
        EmailVerification.objects.filter(
            email=email, created_at__gte=timezone.now() - timedelta(hours=1), user__isnull=True
        )
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    return _seconds_until(oldest + timedelta(hours=1)) if oldest else 60


def _resend_wait(verification: EmailVerification) -> int:
    """Seconds before this code can be replaced (0 when it can be now)."""
    now = timezone.now()
    ready = (verification.last_sent_at or verification.created_at) + RESEND_COOLDOWN
    if verification.failed_attempts >= EmailVerification.MAX_ATTEMPTS and verification.last_failed_at:
        ready = max(ready, verification.last_failed_at + LOCK_COOLDOWN)
    return _seconds_until(ready) if ready > now else 0


def _too_soon(wait: int) -> AuthError:
    return AuthError(
        "resend_cooldown",
        f"Please wait {wait} seconds before asking for another code.",
        status=429,
        retry_after=wait,
    )


def _send(email: str, code: str):
    from ..tasks import send_otp_email
    from .auth_service import _send_later

    _send_later(send_otp_email, email, code)


def _live_code(email: str) -> EmailVerification | None:
    return (
        EmailVerification.objects.filter(email=email, is_used=False, user__isnull=True)
        .order_by("-created_at")
        .first()
    )


def _ensure_email_free(email: str):
    if User.objects.filter(email=email).exists():
        raise AuthError(
            "email_taken",
            "An account already uses this email. Sign in instead.",
            status=409,
            field="email",
        )


# ------------------------------------------------------------------ steps

def request_code(email: str) -> dict:
    email = normalize_email(email)
    _ensure_email_free(email)

    live = _live_code(email)
    if live and not live.is_expired():
        wait = _resend_wait(live)
        if wait:
            raise _too_soon(wait)
    cap_wait = _hourly_cap_wait(email)
    if cap_wait:
        raise AuthError(
            "too_many_codes",
            "Too many codes were sent to this email. Please try again later.",
            status=429,
            retry_after=cap_wait,
        )

    now = timezone.now()
    code = _new_code()
    with transaction.atomic():
        # Any older code for this address stops working
        EmailVerification.objects.filter(email=email, is_used=False, user__isnull=True).update(is_used=True)
        verification = EmailVerification.objects.create(
            email=email, otp_code=code, expires_at=now + CODE_TTL, last_sent_at=now,
        )
        _send(email, code)
    return {
        "message": "We sent a code to your email.",
        "registration_token": str(verification.registration_token),
        "resend_in": int(RESEND_COOLDOWN.total_seconds()),
        "expires_in": int(CODE_TTL.total_seconds()),
    }


def verify_code(email: str, code: str) -> dict:
    email = normalize_email(email)
    verification = _live_code(email)
    if not verification or verification.is_verified:
        raise AuthError("code_expired", "This code is no longer valid. Request a new one.", field="otp_code")
    if verification.failed_attempts >= EmailVerification.MAX_ATTEMPTS:
        raise AuthError(
            "code_locked",
            "Too many incorrect attempts. Request a new code.",
            field="otp_code",
            retry_after=_resend_wait(verification),
        )
    if verification.is_expired():
        raise AuthError("code_expired", "This code has expired. Request a new one.", field="otp_code")

    if not hmac.compare_digest(verification.otp_code.encode(), str(code).strip().encode()):
        EmailVerification.objects.filter(pk=verification.pk).update(
            failed_attempts=F("failed_attempts") + 1, last_failed_at=timezone.now()
        )
        verification.refresh_from_db(fields=["failed_attempts", "last_failed_at"])
        left = EmailVerification.MAX_ATTEMPTS - verification.failed_attempts
        if left <= 0:
            raise AuthError(
                "code_locked",
                "Too many incorrect attempts. Request a new code.",
                field="otp_code",
                retry_after=_resend_wait(verification),
            )
        raise AuthError("code_invalid", "Invalid code. Please try again.", field="otp_code", attempts_left=left)

    # Only one request can turn the code into a verified session
    if not EmailVerification.objects.filter(pk=verification.pk, is_verified=False).update(
        is_verified=True, verified_at=timezone.now()
    ):
        raise AuthError("code_expired", "This code is no longer valid. Request a new one.", field="otp_code")
    return {
        "status": "success",
        "message": "Email verified.",
        "registration_token": str(verification.registration_token),
    }


def resend_code(registration_token) -> dict:
    with transaction.atomic():
        verification = (
            EmailVerification.objects.select_for_update()
            .filter(registration_token=registration_token, is_used=False, user__isnull=True)
            .first()
        )
        if not verification or verification.is_verified:
            raise AuthError(*SESSION_EXPIRED, status=400)
        wait = _resend_wait(verification)
        if wait:
            raise _too_soon(wait)
        cap_wait = _hourly_cap_wait(verification.email)
        if cap_wait:
            raise AuthError(
                "too_many_codes",
                "Too many codes were sent to this email. Please try again later.",
                status=429,
                retry_after=cap_wait,
            )
        now = timezone.now()
        code = _new_code()
        EmailVerification.objects.filter(email=verification.email, is_used=False, user__isnull=True).exclude(
            pk=verification.pk
        ).update(is_used=True)
        verification.otp_code = code
        verification.expires_at = now + CODE_TTL
        verification.failed_attempts = 0
        verification.last_failed_at = None
        verification.last_sent_at = now
        verification.send_count = F("send_count") + 1
        verification.save(
            update_fields=["otp_code", "expires_at", "failed_attempts", "last_failed_at", "last_sent_at", "send_count"]
        )
        _send(verification.email, code)
    return {
        "message": "We sent a new code to your email.",
        "registration_token": str(verification.registration_token),
        "resend_in": int(RESEND_COOLDOWN.total_seconds()),
        "expires_in": int(CODE_TTL.total_seconds()),
    }


def confirm(registration_token, password: str, password_confirm: str) -> User:
    problem = password_problem(password)
    if problem:
        raise AuthError("weak_password", problem, field="password")
    if password != password_confirm:
        raise AuthError("password_mismatch", "Passwords do not match.", field="password_confirm")

    with transaction.atomic():
        verification = (
            EmailVerification.objects.select_for_update()
            .filter(registration_token=registration_token, is_used=False, is_verified=True, user__isnull=True)
            .first()
        )
        if not verification:
            raise AuthError(*SESSION_EXPIRED, status=400)
        _ensure_email_free(verification.email)
        try:
            with transaction.atomic():
                # Inactive until the date of birth step
                user = User.objects.create_user(
                    username=verification.email,
                    email=verification.email,
                    password=password,
                    is_active=False,
                )
        except IntegrityError:
            raise AuthError("email_taken", "An account already uses this email. Sign in instead.", status=409, field="email")
        verification.user = user
        verification.is_used = True
        verification.save(update_fields=["user", "is_used"])
    return user


def _age(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def complete_age_gate(registration_token, date_of_birth: date) -> User:
    """
    Sets the date of birth and opens the account. A retry with the same date
    (the first answer got lost) succeeds again; a different date never does.
    """
    today = timezone.localdate()
    if date_of_birth > today or _age(date_of_birth, today) > 120:
        raise AuthError("dob_invalid", "Enter a valid date of birth.", field="date_of_birth")
    if _age(date_of_birth, today) < MIN_AGE:
        raise AuthError("too_young", "You must be at least 18 years old to use Bondah.", field="date_of_birth")

    with transaction.atomic():
        verification = (
            EmailVerification.objects.select_related("user")
            .filter(registration_token=registration_token, is_used=True, is_verified=True, user__isnull=False)
            .order_by("-created_at")
            .first()
        )
        if not verification:
            raise AuthError(*SESSION_EXPIRED, status=400)
        user = User.objects.select_for_update().get(pk=verification.user_id)
        if user.date_of_birth and user.date_of_birth != date_of_birth:
            raise AuthError("dob_already_set", "Your date of birth is already set.", field="date_of_birth")
        if user.deleted_at or user.status == "banned":
            raise AuthError("account_unavailable", "This account is no longer available.", status=403)
        if not user.date_of_birth or not user.is_active:
            user.date_of_birth = date_of_birth
            user.is_active = True
            # update() skips User.save(), which reverse-geocodes on every save
            User.objects.filter(pk=user.pk).update(date_of_birth=date_of_birth, is_active=True)
    return user


def pending_age_gate_token(user) -> str | None:
    """
    A person who set a password but never finished the 18+ step signs in to
    finish it instead of being told the password is wrong.
    """
    if user.is_active or user.date_of_birth or user.deleted_at:
        return None
    from .auth_service import _age_gate_token

    return _age_gate_token(user)


def unfinished_signup(email: str, password: str) -> User | None:
    """The account behind a correct password whose owner never gave a date of birth.

    Accounts waiting out a deletion are inactive too; those go through normal
    sign-in so it cancels the deletion instead.
    """
    user = (
        User.objects.filter(
            email=normalize_email(email),
            is_active=False,
            date_of_birth__isnull=True,
            deleted_at__isnull=True,
            deletion_requested_at__isnull=True,
        )
        .first()
    )
    if user and user.has_usable_password() and user.check_password(password):
        return user
    return None
