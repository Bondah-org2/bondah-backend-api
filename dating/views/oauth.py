"""
Google and Apple sign-in through Firebase Auth.

The app signs in with Google or Apple using the Firebase SDK and sends the
Firebase ID token here. The account itself lives in Postgres; see
services/auth_service.py for how people are matched to accounts.

The old direct Google/Apple endpoints are in archive/legacy-code/.
"""

from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from dating.openapi.response_serializers import (
    CustomErrorResponseSerializer,
    OAuthLinkAccountResponseSerializer,
    OAuthUnlinkAccountResponseSerializer,
    SocialAccountsListResponseSerializer,
)

from ..models import SocialAccount
from ..serializers import FirebaseSignInSerializer, SocialAccountSerializer, UserProfileSerializer
from ..services import auth_service, onboarding_service
from ..services.auth_service import AuthError


def _error(exc: AuthError):
    response = Response(exc.payload(), status=exc.status)
    if exc.status == 429 and exc.extra.get("retry_after"):
        response["Retry-After"] = str(exc.extra["retry_after"])
    return response


def _too_many():
    return Response(
        {"message": "Too many requests. Please try again in a minute.", "status": "error", "code": "rate_limited"},
        status=status.HTTP_429_TOO_MANY_REQUESTS,
    )


@extend_schema(tags=["Authentication"])
@method_decorator(ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch")
class SocialLoginView(generics.GenericAPIView):
    """
    Sign in or sign up with Google or Apple. Same response as auth/login/,
    plus is_new_user. When registration_token is set the account still needs
    a date of birth: send it to auth/verify-age/ before using the app.
    """

    # Default authenticators stay so a banned account gets the same 401 as
    # auth/login/ (the app ends the session on 401 account_banned)
    permission_classes = [AllowAny]
    serializer_class = FirebaseSignInSerializer

    @extend_schema(responses={200: None, 400: CustomErrorResponseSerializer, 401: CustomErrorResponseSerializer})
    def post(self, request):
        if getattr(request, "limited", False):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = auth_service.social_sign_in(
                serializer.validated_data["firebase_token"], serializer.validated_data["name"]
            )
        except AuthError as exc:
            return _error(exc)

        user = result.user
        from .auth import _selected_role

        return Response(
            {
                "message": "Signed in",
                "status": "success",
                "is_new_user": result.created,
                "deletion_cancelled": result.deletion_cancelled,
                "requires_age_verification": result.registration_token is not None,
                "registration_token": result.registration_token,
                "selected_role": _selected_role(user),
                "onboarding": onboarding_service.state(user),
                "user": UserProfileSerializer(user).data,
                "tokens": auth_service.issue_tokens(user),
            },
            status=status.HTTP_200_OK,
        )


@extend_schema(tags=["Authentication"])
@method_decorator(ratelimit(key="user", rate="10/m", method="POST", block=False), name="dispatch")
class OAuthLinkAccountView(generics.GenericAPIView):
    """Connect Google or Apple to the signed-in account."""

    permission_classes = [IsAuthenticated]
    serializer_class = FirebaseSignInSerializer

    @extend_schema(responses={200: OAuthLinkAccountResponseSerializer, 409: CustomErrorResponseSerializer})
    def post(self, request):
        if getattr(request, "limited", False):
            return _too_many()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            account = auth_service.link_social_account(request.user, serializer.validated_data["firebase_token"])
        except AuthError as exc:
            return _error(exc)
        return Response(
            {
                "message": f"{auth_service.PROVIDER_LABELS[account.provider]} connected",
                "status": "success",
                "social_account": SocialAccountSerializer(account).data,
            }
        )


@extend_schema(tags=["Authentication"])
class OAuthUnlinkAccountView(generics.GenericAPIView):
    """Disconnect Google or Apple. Refused if it is the only way to sign in."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OAuthUnlinkAccountResponseSerializer, 404: CustomErrorResponseSerializer})
    def delete(self, request, provider):
        try:
            auth_service.unlink_social_account(request.user, provider)
        except AuthError as exc:
            return _error(exc)
        label = auth_service.PROVIDER_LABELS.get(provider, provider)
        return Response({"message": f"{label} disconnected", "status": "success"})


@extend_schema(tags=["Authentication"])
class SocialAccountsListView(generics.ListAPIView):
    """Google and Apple accounts connected to the signed-in user."""

    permission_classes = [IsAuthenticated]
    serializer_class = SocialAccountSerializer
    pagination_class = None

    def get_queryset(self):
        return SocialAccount.objects.filter(user=self.request.user, is_active=True).order_by("provider")

    @extend_schema(responses={200: SocialAccountsListResponseSerializer})
    def get(self, request, *args, **kwargs):
        return Response(
            {
                "message": "Connected accounts",
                "status": "success",
                "social_accounts": self.get_serializer(self.get_queryset(), many=True).data,
                "has_password": request.user.has_usable_password(),
            }
        )
