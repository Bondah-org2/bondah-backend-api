"""
Sign-in security.

- Emails are stored and looked up in lowercase.
- One set of password rules for signup, reset and change.
- Wrong passwords slow the account down (1s, 2s, 4s ... up to 15 minutes)
  instead of locking it, so nobody can lock someone else out.
- One-time email codes are random, expire, stop after a few wrong tries and
  are compared in constant time.
- Changing or resetting a password signs out every other device at once.
- Google and Apple sign-in go through Firebase Auth. Postgres stays the only
  user store; Firebase only proves who the person is.
"""

import hashlib
import hmac
import logging
import re
import secrets
import string
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from ..models import EmailVerification, PasswordResetOTP, PasswordResetPurpose, SocialAccount, User

logger = logging.getLogger(__name__)


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra

    def payload(self) -> dict:
        return {"message": self.message, "status": "error", "code": self.code, **self.extra}


# ------------------------------------------------------------------ email

def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def mask_email(email: str) -> str:
    """j***@gmail.com, for notices sent to the other address."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


# --------------------------------------------------------------- password

# Anything that isn't a letter or digit, the same test the app's signup screen uses
_SPECIAL = r"[^A-Za-z0-9]"


def password_problem(password: str) -> str | None:
    """The first rule the password breaks, or None. Same rules as signup."""
    if len(password) < 8:
        return "Password must be at least 8 characters long"
    if len(password) > 128:
        return "Password must be at most 128 characters long"
    if not re.search(r"[A-Z]", password):
        return "Password must contain at least one uppercase letter"
    if not re.search(r"[a-z]", password):
        return "Password must contain at least one lowercase letter"
    if not re.search(r"\d", password):
        return "Password must contain at least one digit"
    if not re.search(_SPECIAL, password):
        return "Password must contain at least one special character"
    return None


def _check_new_password(password: str, field: str = "new_password"):
    problem = password_problem(password)
    if problem:
        raise AuthError("password_weak", problem, field=field)


# ---------------------------------------------------------- sign-in delays

FREE_ATTEMPTS = 3
MAX_DELAY_SECONDS = 15 * 60
FAILURE_MEMORY_SECONDS = 24 * 60 * 60


def _clock() -> float:
    return time.time()


def _delay_keys(scope: str, ident: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"{scope}:{ident}".encode()).hexdigest()[:40]
    return f"auth:fails:{digest}", f"auth:until:{digest}"


def sign_in_wait(scope: str, ident: str) -> int:
    """Seconds this account must wait before the next password try."""
    _, until_key = _delay_keys(scope, ident)
    until = cache.get(until_key) or 0
    return max(0, int(until - _clock() + 0.999))


def record_failure(scope: str, ident: str) -> int:
    """Count a wrong password; returns the wait now in force."""
    fails_key, until_key = _delay_keys(scope, ident)
    cache.add(fails_key, 0, FAILURE_MEMORY_SECONDS)
    try:
        fails = cache.incr(fails_key)
    except ValueError:  # expired between add and incr
        cache.set(fails_key, 1, FAILURE_MEMORY_SECONDS)
        fails = 1
    if fails <= FREE_ATTEMPTS:
        return 0
    delay = min(2 ** (fails - FREE_ATTEMPTS - 1), MAX_DELAY_SECONDS)
    cache.set(until_key, _clock() + delay, FAILURE_MEMORY_SECONDS)
    return delay


def clear_failures(scope: str, ident: str):
    cache.delete_many(list(_delay_keys(scope, ident)))


def ensure_not_delayed(scope: str, ident: str):
    wait = sign_in_wait(scope, ident)
    if wait:
        raise AuthError(
            "sign_in_delayed",
            f"Too many wrong passwords. Try again in {_human_wait(wait)}.",
            status=429,
            retry_after=wait,
        )


def _human_wait(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = (seconds + 59) // 60
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def _check_current_password(user, password: str):
    """Current-password checks are slowed down like sign-in, per account."""
    if not user.has_usable_password():
        raise AuthError(
            "no_password",
            "Your account signs in with Google or Apple. Use Forgot password on the sign-in screen to set a password first.",
        )
    ident = str(user.pk)
    ensure_not_delayed("current_password", ident)
    if not user.check_password(password):
        record_failure("current_password", ident)
        raise AuthError("current_password_wrong", "Your current password is incorrect.", field="current_password")
    clear_failures("current_password", ident)


# -------------------------------------------------------------- sessions

def issue_tokens(user) -> dict:
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def revoke_sessions(user):
    """
    Sign the account out everywhere: every refresh token is blacklisted and
    every access token issued before now is refused by
    StatusAwareJWTAuthentication. Whole seconds, because token iat is.
    """
    now = timezone.now().replace(microsecond=0)
    User.objects.filter(pk=user.pk).update(sessions_revoked_at=now)
    user.sessions_revoked_at = now
    live = OutstandingToken.objects.filter(
        user=user, expires_at__gt=timezone.now(), blacklistedtoken__isnull=True
    ).only("id")
    BlacklistedToken.objects.bulk_create([BlacklistedToken(token=t) for t in live], ignore_conflicts=True)


def token_is_revoked(user, token) -> bool:
    revoked = getattr(user, "sessions_revoked_at", None)
    if not revoked:
        return False
    return int(token.get("iat", 0)) < int(revoked.timestamp())


def _set_password(user, password: str):
    # update() skips User.save(), which reverse-geocodes on every save
    user.set_password(password)
    User.objects.filter(pk=user.pk).update(password=user.password)


# ---------------------------------------------------------- one-time codes

RESET_TOKEN_TTL = timedelta(minutes=15)
SEND_COOLDOWN = timedelta(seconds=60)
MAX_SENDS_PER_HOUR = 5


def _new_code() -> str:
    return "".join(secrets.choice(string.digits) for _ in range(6))


def _codes(email: str, purpose: str, user=None):
    qs = PasswordResetOTP.objects.filter(email=email, purpose=purpose)
    return qs.filter(user=user) if user is not None else qs


def _issue_code(email: str, purpose: str, user=None) -> str | None:
    """A fresh code, or None when this address asked too often."""
    now = timezone.now()
    recent = list(
        _codes(email, purpose, user)
        .filter(created_at__gte=now - timedelta(hours=1))
        .order_by("-created_at")
        .values_list("created_at", flat=True)[:MAX_SENDS_PER_HOUR]
    )
    if len(recent) >= MAX_SENDS_PER_HOUR or (recent and recent[0] > now - SEND_COOLDOWN):
        return None
    code = _new_code()
    with transaction.atomic():
        # Older codes stop working; rows stay for the audit trail
        _codes(email, purpose, user).filter(is_used=False).update(is_used=True)
        PasswordResetOTP.objects.create(email=email, purpose=purpose, user=user, otp=code)
    return code


def _check_code(email: str, purpose: str, code: str, user=None) -> PasswordResetOTP:
    """The live code row if `code` matches it. Wrong tries are counted."""
    record = _codes(email, purpose, user).filter(is_used=False).order_by("-created_at").first()
    invalid = AuthError("code_invalid", "That code is wrong or has expired.", field="otp")
    if not record or record.is_expired():
        raise invalid
    if record.failed_attempts >= PasswordResetOTP.MAX_ATTEMPTS:
        raise AuthError("code_locked", "Too many wrong codes. Ask for a new code.", field="otp")
    if not hmac.compare_digest(record.otp.encode(), str(code).strip().encode()):
        PasswordResetOTP.objects.filter(pk=record.pk).update(failed_attempts=F("failed_attempts") + 1)
        raise invalid
    return record


def _consume(record: PasswordResetOTP, **fields) -> bool:
    """Mark the code used; False if another request used it first."""
    return bool(PasswordResetOTP.objects.filter(pk=record.pk, is_used=False).update(is_used=True, **fields))


def _client_details(request) -> dict:
    ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR", "Unknown")
    return {
        "ip_address": ip,
        "user_agent": request.META.get("HTTP_USER_AGENT", "Unknown device")[:200],
        "reset_time": timezone.now().strftime("%B %d, %Y at %I:%M %p UTC"),
    }


def _send_later(task, *args, **kwargs):
    """Queue an email after commit. A broker outage never fails the request."""
    def send():
        try:
            task.delay(*args, **kwargs)
        except Exception:
            logger.exception("Could not queue %s", getattr(task, "name", task))
    transaction.on_commit(send)


# ---------------------------------------------------------- password reset

def request_password_reset(email: str, request) -> None:
    """
    Email a reset code. Says nothing about whether the account exists: the
    caller always answers the same way, including when the address asked too
    often (that just sends nothing).
    """
    from ..tasks import send_password_reset_email

    email = normalize_email(email)
    user = User.objects.filter(email=email, deleted_at__isnull=True).only("id", "email", "name").first()
    if not user:
        return
    code = _issue_code(email, PasswordResetPurpose.PASSWORD_RESET)
    if not code:
        return
    _send_later(send_password_reset_email, user.email, code, user_name=user.name or "there", **_client_details(request))


def verify_password_reset_code(email: str, code: str) -> str:
    """Swap a correct code for a short-lived reset token."""
    email = normalize_email(email)
    record = _check_code(email, PasswordResetPurpose.PASSWORD_RESET, code)
    token = uuid.uuid4()
    if not _consume(record, verified_at=timezone.now(), reset_token=token):
        raise AuthError("code_invalid", "That code is wrong or has expired.", field="otp")
    return str(token)


def confirm_password_reset(reset_token, new_password: str):
    from ..tasks import send_security_notice_email

    _check_new_password(new_password)
    expired = AuthError("reset_expired", "This reset has expired. Please start again.")
    with transaction.atomic():
        record = (
            PasswordResetOTP.objects.select_for_update()
            .filter(
                reset_token=reset_token,
                purpose=PasswordResetPurpose.PASSWORD_RESET,
                is_used=True,
                verified_at__gte=timezone.now() - RESET_TOKEN_TTL,
            )
            .first()
        )
        if not record:
            raise expired
        user = User.objects.filter(email=record.email, deleted_at__isnull=True).first()
        if not user:
            raise expired
        PasswordResetOTP.objects.filter(pk=record.pk).update(reset_token=None)
        _set_password(user, new_password)
        revoke_sessions(user)
    clear_failures("login", user.email)
    clear_failures("current_password", str(user.pk))
    _send_later(send_security_notice_email, user.email, "password_reset", user_name=user.name or "there")
    return user


# ---------------------------------------------------------- password change

def change_password(user, current_password: str, new_password: str) -> dict:
    """Returns fresh tokens for this device; every other device is signed out."""
    from ..tasks import send_security_notice_email

    _check_current_password(user, current_password)
    _check_new_password(new_password)
    if user.check_password(new_password):
        raise AuthError("password_unchanged", "Your new password must be different from your current one.", field="new_password")
    with transaction.atomic():
        _set_password(user, new_password)
        revoke_sessions(user)
        tokens = issue_tokens(user)
    _send_later(send_security_notice_email, user.email, "password_changed", user_name=user.name or "there")
    return tokens


# ------------------------------------------------------------- email change

def request_email_change(user, current_password: str, new_email: str) -> str:
    from ..tasks import send_otp_email, send_security_notice_email

    new_email = normalize_email(new_email)
    _check_current_password(user, current_password)
    if new_email == user.email:
        raise AuthError("email_unchanged", "That is already your email address.", field="new_email")
    if User.objects.filter(email=new_email).exclude(pk=user.pk).exists():
        raise AuthError("email_taken", "That email is already used by another account.", field="new_email")
    code = _issue_code(new_email, PasswordResetPurpose.LOGIN_INFO_CHANGE, user=user)
    if not code:
        raise AuthError("code_cooldown", "Please wait a minute before asking for another code.", status=429)
    User.objects.filter(pk=user.pk).update(pending_email=new_email)
    user.pending_email = new_email
    name = user.name or "there"
    _send_later(send_otp_email, new_email, code, user_name=name, subject="Confirm your new email address")
    _send_later(send_security_notice_email, user.email, "email_change_requested", user_name=name, other_email=mask_email(new_email))
    return new_email


def resend_email_change_code(user):
    from ..tasks import send_otp_email

    if not user.pending_email:
        raise AuthError("no_pending_email", "There is no email change waiting for a code.")
    code = _issue_code(user.pending_email, PasswordResetPurpose.LOGIN_INFO_CHANGE, user=user)
    if not code:
        raise AuthError("code_cooldown", "Please wait a minute before asking for another code.", status=429)
    _send_later(send_otp_email, user.pending_email, code, user_name=user.name or "there", subject="Confirm your new email address")


def confirm_email_change(user, code: str) -> str:
    from ..tasks import send_security_notice_email

    new_email = user.pending_email
    if not new_email:
        raise AuthError("no_pending_email", "There is no email change waiting for a code.")
    record = _check_code(new_email, PasswordResetPurpose.LOGIN_INFO_CHANGE, code, user=user)
    old_email = user.email
    taken = AuthError("email_taken", "That email was just taken by another account. Try a different one.")
    try:
        with transaction.atomic():
            if not _consume(record):
                raise AuthError("code_invalid", "That code is wrong or has expired.", field="otp")
            if User.objects.filter(email=new_email).exclude(pk=user.pk).exists():
                raise taken
            fields = {"email": new_email, "pending_email": None}
            # username mirrors the sign-up email; keep it in step so the old
            # address can be used to sign up again
            if user.username == old_email:
                fields["username"] = new_email
            User.objects.filter(pk=user.pk).update(**fields)
    except IntegrityError:
        raise taken
    for name, value in fields.items():
        setattr(user, name, value)
    clear_failures("login", old_email)
    _send_later(send_security_notice_email, old_email, "email_changed", user_name=user.name or "there", other_email=mask_email(new_email))
    return new_email


# ---------------------------------------------------- Google / Apple sign-in

PROVIDERS = {"google.com": "google", "apple.com": "apple"}
PROVIDER_LABELS = {"google": "Google", "apple": "Apple"}


@dataclass
class SocialIdentity:
    provider: str
    subject: str  # the provider's own user id (Google sub / Apple sub)
    email: str
    email_verified: bool
    name: str


@dataclass
class SocialSignIn:
    user: User
    created: bool
    deletion_cancelled: bool
    # Set while the account still needs a date of birth (18+ check)
    registration_token: str | None


def verify_social_token(firebase_token: str) -> SocialIdentity:
    from ..integrations.firebase import FirebaseUnavailable, verify_sign_in_token

    try:
        claims = verify_sign_in_token(firebase_token)
    except FirebaseUnavailable:
        raise AuthError("social_unavailable", "Google and Apple sign-in are unavailable right now. Please try again shortly.", status=503)
    if not claims:
        raise AuthError("social_token_invalid", "We couldn't confirm that sign-in. Please try again.", status=401)
    firebase = claims.get("firebase") or {}
    sign_in_provider = firebase.get("sign_in_provider")
    provider = PROVIDERS.get(sign_in_provider)
    subject = ((firebase.get("identities") or {}).get(sign_in_provider) or [None])[0]
    if not provider or not subject:
        raise AuthError("social_provider_unsupported", "Only Google and Apple sign-in are supported.")
    return SocialIdentity(
        provider=provider,
        subject=str(subject),
        email=normalize_email(claims.get("email")),
        email_verified=claims.get("email_verified") is True,
        name=(claims.get("name") or "").strip()[:150],
    )


def _age_gate_token(user) -> str:
    """The registration token VerifyAgeView takes, made the way signup makes it."""
    verification = (
        EmailVerification.objects.filter(user=user, is_verified=True, is_used=True)
        .order_by("-created_at")
        .first()
    )
    if not verification:
        now = timezone.now()
        verification = EmailVerification.objects.create(
            user=user, email=user.email, otp_code=_new_code(), expires_at=now,
            is_verified=True, verified_at=now, is_used=True,
        )
    return str(verification.registration_token)


def social_sign_in(firebase_token: str, fallback_name: str = "") -> SocialSignIn:
    """
    Find the person by their Google/Apple id first. Only if that id is new do
    we look at the email, and an existing account is joined only when the
    provider has verified that email. New accounts start inactive and go
    through the same 18+ step as email signup.
    """
    from ..authentication import AccountBanned
    from . import account_service

    identity = verify_social_token(firebase_token)
    created = False
    with transaction.atomic():
        account = (
            SocialAccount.objects.select_for_update()
            .select_related("user")
            .filter(provider=identity.provider, provider_user_id=identity.subject)
            .first()
        )
        if account and account.is_active and not account.user.deleted_at:
            user = account.user
        else:
            if not identity.email:
                raise AuthError("email_required", "We need your email address to create your account. Please allow email access and try again.")
            user = User.objects.select_for_update().filter(email=identity.email).first()
            if user and not identity.email_verified:
                raise AuthError(
                    "account_exists",
                    "An account with this email already exists. Sign in with your email and password.",
                    status=409,
                )
            if user is None:
                try:
                    with transaction.atomic():
                        user = User.objects.create_user(
                            email=identity.email,
                            password=None,
                            username=identity.email,
                            name=identity.name or (fallback_name or "").strip()[:150],
                            is_active=False,
                        )
                except IntegrityError:
                    raise AuthError("account_exists", "An account with this email already exists. Sign in with your email and password.", status=409)
                created = True
            provider_data = {"email": identity.email, "email_verified": identity.email_verified, "name": identity.name}
            if account:
                account.user = user
                account.is_active = True
                account.provider_data = provider_data
                account.save(update_fields=["user", "is_active", "provider_data", "updated_at"])
            else:
                SocialAccount.objects.create(
                    user=user, provider=identity.provider, provider_user_id=identity.subject,
                    provider_data=provider_data, is_active=True,
                )

        if user.deleted_at:
            raise AuthError("account_unavailable", "This account is no longer available.", status=403)
        if user.status == "banned":
            raise AccountBanned({"detail": user.status_reason or AccountBanned.default_detail, "code": "account_banned"})
        deletion_cancelled = account_service.cancel_deletion(user)
        registration_token = None
        if not user.is_active:
            if user.date_of_birth is None:
                registration_token = _age_gate_token(user)
            else:
                raise AuthError("account_disabled", "This account is disabled.", status=403)

    return SocialSignIn(user=user, created=created, deletion_cancelled=deletion_cancelled, registration_token=registration_token)


def link_social_account(user, firebase_token: str) -> SocialAccount:
    identity = verify_social_token(firebase_token)
    label = PROVIDER_LABELS[identity.provider]
    with transaction.atomic():
        account = (
            SocialAccount.objects.select_for_update()
            .filter(provider=identity.provider, provider_user_id=identity.subject)
            .first()
        )
        if account and account.is_active and account.user_id != user.pk:
            raise AuthError("social_account_taken", f"That {label} account is already connected to another Bondah account.", status=409)
        other = (
            SocialAccount.objects.filter(user=user, provider=identity.provider, is_active=True)
            .exclude(provider_user_id=identity.subject)
            .exists()
        )
        if other:
            raise AuthError("provider_already_linked", f"A different {label} account is already connected. Remove it first.", status=409)
        provider_data = {"email": identity.email, "email_verified": identity.email_verified, "name": identity.name}
        if account:
            account.user = user
            account.is_active = True
            account.provider_data = provider_data
            account.save(update_fields=["user", "is_active", "provider_data", "updated_at"])
            return account
        return SocialAccount.objects.create(
            user=user, provider=identity.provider, provider_user_id=identity.subject,
            provider_data=provider_data, is_active=True,
        )


def unlink_social_account(user, provider: str):
    with transaction.atomic():
        accounts = list(SocialAccount.objects.select_for_update().filter(user=user, is_active=True))
        target = next((a for a in accounts if a.provider == provider), None)
        if not target:
            raise AuthError("not_linked", f"No {PROVIDER_LABELS.get(provider, provider)} account is connected.", status=404)
        if not user.has_usable_password() and len(accounts) == 1:
            raise AuthError(
                "last_sign_in_method",
                "This is your only way to sign in. Set a password with Forgot password before removing it.",
            )
        SocialAccount.objects.filter(pk=target.pk).update(is_active=False, updated_at=timezone.now())
