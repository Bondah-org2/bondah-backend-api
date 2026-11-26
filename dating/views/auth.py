from dating.serializers import TwoStepVerifyOTPSerializer
import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework import generics
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError as DRFValidationError
from django_ratelimit.decorators import ratelimit
from django.utils.decorators import method_decorator
from ..models import DeviceRegistration
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.tokens import RefreshToken
from ..serializers import CustomLoginSerializer, PasswordResetSerializer, PasswordResetConfirmSerializer, ChangeLoginInfoSerializer, ChangePasswordSerializer, ChangeEmailSerializer, UserProfileSerializer, VerifyAgeSerializer, UserLogoutRequestSerializer, UserLoginRequestSerializer, TokenRefreshRequestSerializer, RegisterRequestOTPSerializer, VerifyOTPSerializer, ResendEmailOTPSerializer, PasswordResetResendSerializer, OTPSerializer, ConfirmRegistrationSerializer, MessageResponseSerializer
from ..services import auth_service, onboarding_service, registration_service
from ..services.auth_service import AuthError
from rest_framework.permissions import AllowAny, IsAuthenticated
from drf_spectacular.utils import extend_schema, inline_serializer
from dating.openapi.response_serializers import CustomErrorResponseSerializer, StatusMessageSerializer, TokenRefreshResponseSerializer, ValidationErrorResponseSerializer, RegisterRequestOTPResponseSerializer, RegisterVerifyOTPResponseSerializer, UserRegisterResponseSerializer, UserRegisterErrorSerializer, UserLoginResponseSerializer, UserLoginValidationErrorSerializer, UserLoginUnauthorizedSerializer, UserLoginErrorSerializer
from rest_framework.generics import GenericAPIView

User = get_user_model()
logger = logging.getLogger(__name__)


def _auth_error(exc: AuthError):
    response = Response(exc.payload(), status=exc.status)
    if exc.status == 429 and exc.extra.get("retry_after"):
        response["Retry-After"] = str(exc.extra["retry_after"])
    return response


def _too_many(message="Too many requests. Please try again in a minute."):
    return Response({"message": message, "status": "error", "code": "rate_limited"}, status=status.HTTP_429_TOO_MANY_REQUESTS)


# Same answer whether or not the address has an account
RESET_REQUESTED = {"message": "If an account uses this email, we've sent it a code.", "status": "success"}


# =============================================================================
# MOBILE APP AUTHENTICATION VIEWS
# =============================================================================
def _limited(request) -> bool:
    return getattr(request, "limited", False)


def _signed_in_payload(user, **extra) -> dict:
    """What every finished sign-in returns, so the app starts the session one way."""
    return {
        "status": "success",
        "selected_role": _selected_role(user),
        "onboarding": onboarding_service.state(user),
        "user": UserProfileSerializer(user).data,
        **extra,
    }


_signup_rate = method_decorator(ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch")


@extend_schema(
    tags=["Authentication"],
    request=RegisterRequestOTPSerializer,
    responses={201: RegisterRequestOTPResponseSerializer, 400: ValidationErrorResponseSerializer},
    description=(
        "Email a 6-digit code. Errors carry a `code`: email_taken (409), "
        "resend_cooldown or too_many_codes (429, with retry_after seconds)."
    ),
)
@_signup_rate
class RegisterRequestOTPView(GenericAPIView):
    serializer_class = RegisterRequestOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        if _limited(request):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            data = registration_service.request_code(serializer.validated_data["email"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response(data, status=status.HTTP_201_CREATED)


@extend_schema(
    tags=["Authentication"],
    request=VerifyOTPSerializer,
    responses={200: RegisterVerifyOTPResponseSerializer, 400: ValidationErrorResponseSerializer},
    description=(
        "Check the code. Errors carry a `code`: code_invalid (with attempts_left), "
        "code_locked (with retry_after until a new code can be asked for), code_expired."
    ),
)
@_signup_rate
class VerifyOTPView(GenericAPIView):
    serializer_class = VerifyOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        if _limited(request):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            data = registration_service.verify_code(
                serializer.validated_data["email"], serializer.validated_data["otp_code"]
            )
        except AuthError as exc:
            return _auth_error(exc)
        return Response(data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Authentication"],
    request=ConfirmRegistrationSerializer,
    responses={201: UserRegisterResponseSerializer, 400: ValidationErrorResponseSerializer},
    description=(
        "Set the password and create the account. It stays inactive until auth/verify-age/. "
        "Errors carry a `code`: weak_password, password_mismatch, session_expired, email_taken."
    ),
)
@_signup_rate
class ConfirmRegistrationView(GenericAPIView):
    serializer_class = ConfirmRegistrationSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        if _limited(request):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            user = registration_service.confirm(
                data["registration_token"], data["password"], data["password_confirm"]
            )
        except AuthError as exc:
            return _auth_error(exc)
        return Response(
            {
                "user": {"id": user.id, "email": user.email, "status": user.status, "is_active": user.is_active},
                "tokens": auth_service.issue_tokens(user),
            },
            status=status.HTTP_201_CREATED,
        )


@extend_schema(
    tags=["Authentication"],
    request=ResendEmailOTPSerializer,
    responses={200: RegisterRequestOTPResponseSerializer, 400: ValidationErrorResponseSerializer},
    description=(
        "A fresh code on the same registration token. Errors carry a `code`: "
        "resend_cooldown or too_many_codes (429, with retry_after), session_expired."
    ),
)
@_signup_rate
class ResendEmailOTPView(GenericAPIView):
    serializer_class = ResendEmailOTPSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        if _limited(request):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            data = registration_service.resend_code(serializer.validated_data["registration_token"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response(data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Onboarding Verification"],
    request=VerifyAgeSerializer,
    responses={
        200: MessageResponseSerializer,
        400: ValidationErrorResponseSerializer,
        500: CustomErrorResponseSerializer,
    },
    description=(
        "The 18+ step that opens a new account (email or Google/Apple). Returns the "
        "user, selected_role and onboarding like sign-in; the app keeps the tokens it "
        "already has. Errors carry a `code`: too_young, dob_invalid, dob_already_set, session_expired."
    ),
)
@_signup_rate
class VerifyAgeView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if _limited(request):
            return _too_many()
        serializer = VerifyAgeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = registration_service.complete_age_gate(
                serializer.validated_data["registration_token"],
                serializer.validated_data["date_of_birth"],
            )
        except AuthError as exc:
            return _auth_error(exc)
        return Response(_signed_in_payload(user, message="Updated successfully"), status=status.HTTP_200_OK)


# -------------------------
# User Login
# -------------------------
def _selected_role(user):
    role = onboarding_service.selected_role(user)
    # Only an approved bondmaker opens in bondmaker mode
    if role == "bondmaker" and not user.is_matchmaker:
        return "looking_for_love"
    return role or ("bondmaker" if user.is_matchmaker else "looking_for_love")


@extend_schema(
    tags=["Authentication"],
    responses={
        200: UserLoginResponseSerializer,
        400: UserLoginValidationErrorSerializer,
        401: UserLoginUnauthorizedSerializer,
        500: UserLoginErrorSerializer,
    },
)
@method_decorator(
    ratelimit(key="ip", rate="5/m", method="POST", block=False), name="dispatch"
)
class UserLoginView(GenericAPIView):
    serializer_class = UserLoginRequestSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):

        if _limited(request):
            return _too_many()

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"]
        password = serializer.validated_data["password"]

        try:
            # Wrong passwords slow this account down; the check runs before
            # the password is looked at, and the same for unknown emails
            try:
                auth_service.ensure_not_delayed("login", email)
            except AuthError as exc:
                return _auth_error(exc)

            # Set a password but left before the 18+ step: finish it now
            unfinished = registration_service.unfinished_signup(email, password)
            if unfinished:
                auth_service.clear_failures("login", email)
                return Response(
                    {
                        "status": "success",
                        "requires_age_verification": True,
                        "registration_token": registration_service.pending_age_gate_token(unfinished),
                        "tokens": auth_service.issue_tokens(unfinished),
                        "user": {"id": unfinished.id, "email": unfinished.email},
                    },
                    status=status.HTTP_200_OK,
                )

            login_serializer = CustomLoginSerializer(data={"email": email, "password": password})
            try:
                login_serializer.is_valid(raise_exception=True)
            except DRFValidationError:
                auth_service.record_failure("login", email)
                raise
            auth_service.clear_failures("login", email)
            user = login_serializer.validated_data["user"]
            deletion_cancelled = login_serializer.validated_data.get("deletion_cancelled", False)

            refresh = RefreshToken.for_user(user)
            return Response(
                {
                    "message": "Login successful",
                    "status": "success",
                    "deletion_cancelled": deletion_cancelled,
                    # The mode the user was last in (a bondmaker can use the app as a love seeker)
                    "selected_role": _selected_role(user),
                    # Where the app should go next (setup step, application status or the app)
                    "onboarding": onboarding_service.state(user),
                    "user": UserProfileSerializer(user).data,
                    "tokens": {
                        "access": str(refresh.access_token),
                        "refresh": str(refresh),
                    },
                },
                status=status.HTTP_200_OK,
            )

        except APIException:
            # Wrong email or password (400) or a banned account (401), not a server error
            raise
        except Exception:
            logger.exception("Login failed")
            return Response(
                {"message": "Sign-in failed. Please try again.", "status": "error"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# -------------------------
# User Logout
# -------------------------
@extend_schema(
    tags = ['Authentication'],
    request=UserLogoutRequestSerializer,
    responses={
        200: inline_serializer(
            name="LogoutResponse",
            fields={
                "message": serializers.CharField(),
                "status": serializers.CharField(),
            },
        ),
        400: inline_serializer(
            name="ErrorResponse",
            fields={
                "message": serializers.CharField(),
                "status": serializers.CharField(),
            },
        ),
    },
)
@extend_schema(
    tags=["Authentication"],
    )
class UserLogoutView(GenericAPIView):
    serializer_class = UserLogoutRequestSerializer
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        refresh_token = serializer.validated_data.get("refresh_token")
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                user_id = token.get("user_id")
                token.blacklist()
            except Exception:
                return Response(
                    {"message": "Invalid or expired token", "status": "error"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Stop push notifications to this phone; the valid refresh token
            # proves which account is signing out of it
            device_id = request.META.get("HTTP_X_DEVICE_ID")
            if device_id and user_id:
                DeviceRegistration.objects.filter(
                    user_id=user_id, device_id=device_id
                ).update(is_active=False)

        return Response(
            {"message": "Logout successful", "status": "success"},
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Authentication"],
    )
@extend_schema(
    request=TokenRefreshRequestSerializer,
    responses={
        200: TokenRefreshResponseSerializer,
        400: TokenRefreshResponseSerializer,
        401: TokenRefreshResponseSerializer,
    },
)
class TokenRefreshView(generics.GenericAPIView):
    serializer_class = TokenRefreshRequestSerializer
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from rest_framework_simplejwt.exceptions import TokenError
        from rest_framework_simplejwt.serializers import TokenRefreshSerializer
        from rest_framework_simplejwt.tokens import RefreshToken

        from ..authentication import AccountBanned

        refresh_token = serializer.validated_data["refresh_token"]
        try:
            parsed = RefreshToken(refresh_token)
            user_id = parsed.get("user_id")
        except TokenError:
            return Response(
                {"message": "Session expired. Please sign in again.", "status": "error", "code": "token_invalid"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        user = User.objects.filter(pk=user_id).only("id", "is_active", "status", "status_reason", "sessions_revoked_at").first()
        if not user or not user.is_active or auth_service.token_is_revoked(user, parsed):
            return Response(
                {"message": "Session expired. Please sign in again.", "status": "error", "code": "token_invalid"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        if user.status == "banned":
            raise AccountBanned({"detail": user.status_reason or AccountBanned.default_detail, "code": "account_banned"})

        # Rotates the refresh token and blacklists the old one (SIMPLE_JWT settings)
        refreshed = TokenRefreshSerializer(data={"refresh": refresh_token})
        try:
            refreshed.is_valid(raise_exception=True)
        except TokenError:
            return Response(
                {"message": "Session expired. Please sign in again.", "status": "error", "code": "token_invalid"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        tokens = refreshed.validated_data
        return Response(
            {
                "message": "Token refreshed successfully",
                "status": "success",
                "tokens": {"access": tokens["access"], "refresh": tokens.get("refresh", refresh_token)},
            },
            status=status.HTTP_200_OK,
        )



# -------------------------
# Password and email change (signed in)
# -------------------------
@extend_schema(
    tags=["Authentication"],
    request=ChangePasswordSerializer,
    responses={200: None, 400: CustomErrorResponseSerializer, 429: CustomErrorResponseSerializer},
)
class ChangePasswordView(generics.GenericAPIView):
    """
    Change the password with the current one. Every other device is signed
    out; the response carries fresh tokens for this one.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ChangePasswordSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            tokens = auth_service.change_password(request.user, data["current_password"], data["new_password"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "Password changed. Other devices have been signed out.", "status": "success", "tokens": tokens})


@extend_schema(
    tags=["Authentication"],
    request=ChangeEmailSerializer,
    responses={200: None, 400: CustomErrorResponseSerializer, 429: CustomErrorResponseSerializer},
)
class ChangeEmailView(generics.GenericAPIView):
    """
    Start an email change: a code goes to the new address and a notice to the
    current one. Confirm with auth/two-step-verification/verify/.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ChangeEmailSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            pending = auth_service.request_email_change(request.user, data["current_password"], data["new_email"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "We've sent a code to your new email.", "status": "success", "pending_email": pending})


@extend_schema(
    tags=["Authentication"],
    request=ChangeLoginInfoSerializer,
    responses={200: None, 400: CustomErrorResponseSerializer},
)
class ChangeLoginInfoView(generics.GenericAPIView):
    """Older combined endpoint, kept for compatibility. Same rules as the two above."""

    permission_classes = [IsAuthenticated]
    serializer_class = ChangeLoginInfoSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        tokens = None
        try:
            if data.get("new_password"):
                tokens = auth_service.change_password(request.user, data["current_password"], data["new_password"])
            if data.get("new_email"):
                auth_service.request_email_change(request.user, data["current_password"], data["new_email"])
        except AuthError as exc:
            return _auth_error(exc)
        body = {
            "message": "We've sent a code to your new email." if data.get("new_email") else "Password changed.",
            "status": "success",
            "requires_verification": bool(data.get("new_email")),
        }
        if tokens:
            body["tokens"] = tokens
        return Response(body)


@extend_schema(
    tags=["Authentication"],
    request=TwoStepVerifyOTPSerializer,
    responses={200: None, 400: CustomErrorResponseSerializer},
)
@method_decorator(ratelimit(key="user", rate="10/m", method="POST", block=False), name="dispatch")
class TwoStepVerifyOTPView(generics.GenericAPIView):
    """Enter the code sent to the new address to finish an email change."""

    permission_classes = [IsAuthenticated]
    serializer_class = TwoStepVerifyOTPSerializer

    def post(self, request, *args, **kwargs):
        if getattr(request, "limited", False):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            email = auth_service.confirm_email_change(request.user, serializer.validated_data["otp"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "Email updated", "status": "success", "email": email})


@extend_schema(
    tags=["Authentication"],
    request=None,
    responses={200: StatusMessageSerializer, 400: CustomErrorResponseSerializer, 429: CustomErrorResponseSerializer},
)
class TwoStepResendOTPView(generics.GenericAPIView):
    """Send a new code to the pending address."""

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        try:
            auth_service.resend_email_change_code(request.user)
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "We've sent a new code to your new email.", "status": "success"})


# -------------------------
# Forgotten password (signed out)
# -------------------------
@extend_schema(
    tags=["Authentication"],
    request=PasswordResetSerializer,
    responses={200: StatusMessageSerializer, 429: CustomErrorResponseSerializer},
)
@method_decorator(ratelimit(key="ip", rate="10/h", method="POST", block=False), name="dispatch")
class PasswordResetView(generics.GenericAPIView):
    """Email a reset code. Answers the same whether or not the account exists."""

    serializer_class = PasswordResetSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        if getattr(request, "limited", False):
            return _too_many("Too many requests. Please try again later.")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        auth_service.request_password_reset(serializer.validated_data["email"], request)
        return Response(RESET_REQUESTED, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Authentication"],
    request=PasswordResetResendSerializer,
    responses={200: StatusMessageSerializer, 429: CustomErrorResponseSerializer},
)
class PasswordResendOTPView(PasswordResetView):
    """Same as auth/password-reset/ (and shares its limit): a new code replaces the old one."""

    serializer_class = PasswordResetResendSerializer


@extend_schema(
    tags=["Authentication"],
    request=OTPSerializer,
    responses={200: None, 400: CustomErrorResponseSerializer, 429: CustomErrorResponseSerializer},
)
@method_decorator(ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch")
class PasswordResetVerifyOTPView(generics.GenericAPIView):
    """Swap the emailed code for a reset token that works for 15 minutes."""

    permission_classes = [AllowAny]
    authentication_classes = []
    serializer_class = OTPSerializer

    def post(self, request, *args, **kwargs):
        if getattr(request, "limited", False):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            token = auth_service.verify_password_reset_code(data["email"], data["otp"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "Code verified", "status": "success", "reset_token": token})


@extend_schema(
    tags=["Authentication"],
    request=PasswordResetConfirmSerializer,
    responses={200: StatusMessageSerializer, 400: CustomErrorResponseSerializer},
)
@method_decorator(ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch")
class PasswordResetConfirmView(generics.GenericAPIView):
    """Set the new password. Every device is signed out."""

    serializer_class = PasswordResetConfirmSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        if getattr(request, "limited", False):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            auth_service.confirm_password_reset(data["reset_token"], data["new_password"])
        except AuthError as exc:
            return _auth_error(exc)
        return Response({"message": "Password reset. You can now sign in.", "status": "success"})
