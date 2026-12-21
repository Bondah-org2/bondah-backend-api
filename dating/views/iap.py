"""In-app purchase endpoints: the app's purchase API and the store webhooks."""

import functools
import logging

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import StorePurchase, Wallet
from ..serializers.iap import StorePurchaseSerializer, SubmitPurchaseSerializer, SyncPurchasesSerializer
from ..services import subscription_service
from ..services.iap import apple, google, notifications, purchases
from ..services.iap.types import StoreUnavailable, VerificationFailed

logger = logging.getLogger(__name__)


def _wallet_and_plan(user) -> dict:
    wallet, _ = Wallet.objects.get_or_create(user=user)
    subscription_service.invalidate(user.id)
    return {
        "wallet": {
            "available_balance": wallet.available_balance,
            "locked_balance": wallet.locked_balance,
            "coin_debt": wallet.coin_debt,
        },
        "entitlements": subscription_service.entitlements_for(user).as_dict(),
    }


@extend_schema(tags=["In-app purchases"])
class StoreConfigView(APIView):
    """The account token the app passes to the store with every purchase.

    iOS: appAccountToken. Android: obfuscatedAccountId. The store returns it
    in its own records, which is how the server knows who paid.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({
            "account_token": purchases.account_token_for(request.user),
            "stores": {"ios": apple.is_configured(), "android": google.is_configured()},
        })


@extend_schema(tags=["In-app purchases"], request=SubmitPurchaseSerializer)
class VerifyPurchaseView(APIView):
    """Verify one store transaction with Apple / Google and apply it once.

    The app finishes the store transaction only when `finish` is true.
    """

    permission_classes = [IsAuthenticated]
    throttle_scope = "iap_verify"

    def post(self, request):
        serializer = SubmitPurchaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        outcome = purchases.submit(request.user, **serializer.validated_data)
        code = status.HTTP_503_SERVICE_UNAVAILABLE if outcome.status == "retry" else status.HTTP_200_OK
        return Response({**outcome.as_dict(), **_wallet_and_plan(request.user)}, status=code)


@extend_schema(tags=["In-app purchases"], request=SyncPurchasesSerializer)
class SyncPurchasesView(APIView):
    """Verify every unfinished store transaction the app holds (launch, restore)."""

    permission_classes = [IsAuthenticated]
    throttle_scope = "iap_verify"

    def post(self, request):
        serializer = SyncPurchasesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        results = [
            purchases.submit(request.user, **item).as_dict()
            for item in serializer.validated_data["purchases"]
        ]
        return Response({"results": results, **_wallet_and_plan(request.user)})


class PurchaseHistoryPagination(CursorPagination):
    page_size = 30
    ordering = ("-created_at", "-id")


@extend_schema(tags=["In-app purchases"])
class PurchaseHistoryView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = StorePurchaseSerializer
    pagination_class = PurchaseHistoryPagination

    def get_queryset(self):
        return StorePurchase.objects.filter(user=self.request.user)


# ---------------------------------------------------------------- webhooks


@extend_schema(exclude=True)
class AppleNotificationView(APIView):
    """App Store Server Notifications V2. Authenticated by Apple's JWS signature."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        signed = request.data.get("signedPayload") if isinstance(request.data, dict) else None
        if not isinstance(signed, str) or len(signed) > 100_000:
            return Response({"detail": "Missing signedPayload."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            notifications.receive_apple(signed)
        except VerificationFailed as exc:
            logger.warning("Rejected Apple notification: %s", exc.code)
            return Response({"detail": "Invalid notification."}, status=status.HTTP_400_BAD_REQUEST)
        except StoreUnavailable as exc:
            logger.error("Apple notification not verifiable now: %s", exc)
            return Response(status=status.HTTP_503_SERVICE_UNAVAILABLE)  # Apple retries
        return Response(status=status.HTTP_200_OK)


@functools.lru_cache(maxsize=1)
def _google_request():
    from google.auth.transport import requests as google_requests

    return google_requests.Request()


def verify_pubsub_token(authorization: str) -> bool:
    """Check the OIDC token Pub/Sub signs each push with (audience + sender)."""
    if not settings.GOOGLE_RTDN_AUDIENCE or not settings.GOOGLE_RTDN_SERVICE_ACCOUNT:
        return False
    if not authorization.startswith("Bearer "):
        return False
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(
            authorization[len("Bearer "):], _google_request(), audience=settings.GOOGLE_RTDN_AUDIENCE
        )
    except ValueError:
        return False
    return (
        claims.get("email") == settings.GOOGLE_RTDN_SERVICE_ACCOUNT
        and bool(claims.get("email_verified"))
    )


@extend_schema(exclude=True)
class GoogleNotificationView(APIView):
    """Google Play real-time developer notifications (Pub/Sub push)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        if not verify_pubsub_token(request.headers.get("Authorization", "")):
            return Response(status=status.HTTP_401_UNAUTHORIZED)
        if not isinstance(request.data, dict):
            return Response(status=status.HTTP_400_BAD_REQUEST)
        try:
            notifications.receive_google(request.data)
        except VerificationFailed as exc:
            # Authentic but unusable (another app, malformed): acknowledge so
            # Pub/Sub stops redelivering it.
            logger.warning("Ignored Google notification: %s", exc.code)
        return Response(status=status.HTTP_204_NO_CONTENT)
