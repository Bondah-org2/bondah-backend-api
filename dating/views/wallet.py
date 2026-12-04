from rest_framework.response import Response
from rest_framework import status
from rest_framework import generics
from rest_framework.pagination import CursorPagination
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from ..models import BondcoinPackage, GiftCategory, GiftTransaction, Wallet, WalletTransaction, VirtualGift
from django.contrib.auth import get_user_model
from ..serializers import WalletTransactionSerializer, WalletSerializer, SendGiftSerializer, ConvertGiftSerializer, BondcoinPackageSerializer, ReceivedGiftSerializer, RedeemableGiftsSerializer, RedeemGiftsSerializer, VirtualGiftSerializer, GiftCatalogCategorySerializer
from ..services.gift_service import catalog_cache_key, send_gift, convert_gift_to_coins, redeem_gifts, redeemable_gifts
from ..services.wallet_service import InsufficientFunds
from rest_framework.permissions import AllowAny, IsAuthenticated
from drf_spectacular.utils import extend_schema

User = get_user_model()


# =============================================================================
# BONDCOIN WALLET VIEWS (NEW FROM FIGMA)
# =============================================================================
@extend_schema(
    tags=["Wallets"],
    )
class BondcoinPackageListView(generics.ListAPIView):
    """
    List all active Bondcoin packages available for purchase
    """

    serializer_class = BondcoinPackageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BondcoinPackage.objects.filter(is_active=True).order_by(
            "bondcoin_amount"
        )


@extend_schema(
    tags=["Gifts"],
    )
class GiftCategoryListView(generics.ListAPIView):
    """
    List all gift categories
    """

    permission_classes = [AllowAny]

    def get_serializer_class(self):
        from ..serializers import GiftCategorySerializer

        return GiftCategorySerializer

    def get_queryset(self):
        from ..models import GiftCategory

        return GiftCategory.objects.filter(is_active=True)


@extend_schema(
    tags=["Gifts"],
    )
class VirtualGiftListView(generics.ListAPIView):
    """
    List virtual gifts, optionally filtered by category
    """

    permission_classes = [AllowAny]

    def get_serializer_class(self):
        from ..serializers import VirtualGiftSerializer

        return VirtualGiftSerializer

    def get_queryset(self):
        from ..models import VirtualGift

        queryset = VirtualGift.objects.filter(is_active=True).select_related("category")

        category_id = self.request.query_params.get("category")
        if category_id:
            queryset = queryset.filter(category_id=category_id)

        return queryset


@extend_schema(
    tags=["Gifts"],
    )
class VirtualGiftDetailView(generics.RetrieveAPIView):
    """
    Retrieve a specific virtual gift
    """
    permission_classes = [AllowAny]
    serializer_class = VirtualGiftSerializer

    def get_queryset(self):
        return VirtualGift.objects.filter(is_active=True).select_related("category")


GIFT_CATALOG_CACHE_SECONDS = 600


@extend_schema(
    tags=["Gifts"],
    responses=GiftCatalogCategorySerializer(many=True),
    description=(
        "Everything the gift sheet needs in one call: the active categories in "
        "tab order, each with its active gifts in display order. `icon_url` is "
        "a signed link that expires after about an hour, or null when the gift "
        "has no image yet."
    ),
)
class GiftCatalogView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = GiftCatalogCategorySerializer
    pagination_class = None

    def get_queryset(self):
        active_gifts = VirtualGift.objects.filter(is_active=True).order_by(
            "sort_order", "cost_bondcoins", "id"
        )
        return (
            GiftCategory.objects.filter(is_active=True)
            .prefetch_related(Prefetch("gifts", queryset=active_gifts, to_attr="active_gifts"))
            .order_by("sort_order", "id")
        )

    def get(self, request, *args, **kwargs):
        # Cached before rendering: r2:// refs are still unsigned here, and the
        # renderer signs them fresh on every response. Bundled image links are
        # absolute, so the key includes the host they were built for.
        key = catalog_cache_key(request.build_absolute_uri("/"))
        data = cache.get(key)
        if data is None:
            data = self.get_serializer(self.get_queryset(), many=True).data
            cache.set(key, data, GIFT_CATALOG_CACHE_SECONDS)
        return Response(data)


def _error_message(exc: ValidationError) -> str:
    return exc.messages[0] if exc.messages else "Request failed."


@extend_schema(
    tags=["Gifts"],
    )
class SendGiftView(generics.GenericAPIView):
    serializer_class = SendGiftSerializer
    permission_classes = [IsAuthenticated]
    throttle_scope = "wallet_write"

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            gift_tx, created = send_gift(
                request.user,
                recipient_id=data["receiver_id"],
                gift_id=data["gift_id"],
                idempotency_key=data["idempotency_key"],
                quantity=data["quantity"],
                context_type=data["context_type"],
                context_id=data.get("context_id"),
                message=data.get("message", ""),
            )
        except InsufficientFunds:
            # Caught before ValidationError (its parent): the app shows the
            # "Not enough BondCoin" step for this code.
            return Response(
                {"detail": "Not enough coins to send this gift.", "code": "insufficient_coins"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except ValidationError as exc:
            return Response({"detail": _error_message(exc)}, status=status.HTTP_400_BAD_REQUEST)

        wallet = Wallet.objects.get(user=request.user)
        return Response(
            {
                "gift_transaction_id": gift_tx.id,
                "total_cost": gift_tx.total_cost,
                "available_balance": wallet.available_balance,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Gifts"],
    )
class ConvertGiftView(generics.GenericAPIView):
    serializer_class = ConvertGiftSerializer
    permission_classes = [IsAuthenticated]
    throttle_scope = "wallet_write"

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            gift_tx = convert_gift_to_coins(
                request.user,
                gift_transaction_id=serializer.validated_data["gift_transaction_id"],
            )
        except ValidationError as exc:
            return Response({"detail": _error_message(exc)}, status=status.HTTP_400_BAD_REQUEST)

        wallet = Wallet.objects.get(user=request.user)
        return Response(
            {
                "gift_transaction_id": gift_tx.id,
                "coins_received": gift_tx.converted_coins,
                "available_balance": wallet.available_balance,
            },
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Gifts"],
    description="The gift catalog with how many of each the user can redeem and the coins they give.",
    )
class RedeemableGiftsView(generics.GenericAPIView):
    serializer_class = RedeemableGiftsSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get(self, request, *args, **kwargs):
        return Response(self.get_serializer(redeemable_gifts(request.user)).data)


@extend_schema(
    tags=["Gifts"],
    description="Redeem every received gift for coins, or every one of `gift_id`.",
    )
class RedeemGiftsView(generics.GenericAPIView):
    serializer_class = RedeemGiftsSerializer
    permission_classes = [IsAuthenticated]
    throttle_scope = "wallet_write"

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            count, coins = redeem_gifts(
                request.user, gift_id=serializer.validated_data.get("gift_id")
            )
        except ValidationError as exc:
            return Response({"detail": _error_message(exc)}, status=status.HTTP_400_BAD_REQUEST)

        wallet, _ = Wallet.objects.get_or_create(user=request.user)
        return Response(
            {
                "gifts_redeemed": count,
                "coins_received": coins,
                "available_balance": wallet.available_balance,
            }
        )


@extend_schema(
    tags=["Gifts"],
    )
class ReceivedGiftListView(generics.ListAPIView):
    """Gifts the user has received, newest first. ?converted=false for the ones still to convert."""

    serializer_class = ReceivedGiftSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = GiftTransaction.objects.filter(recipient=self.request.user)
        converted = self.request.query_params.get("converted")
        if converted in ("false", "0"):
            qs = qs.filter(converted_at__isnull=True)
        elif converted in ("true", "1"):
            qs = qs.filter(converted_at__isnull=False)
        return qs.select_related("sender", "gift").order_by("-created_at")

    def get_serializer_context(self):
        from ..models import PlatformSettings

        context = super().get_serializer_context()
        context["gift_conversion_percent"] = PlatformSettings.current().gift_conversion_percent
        return context


@extend_schema(
    tags=["Wallet"],
    )
class MyWalletView(generics.RetrieveAPIView):
    serializer_class = WalletSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        wallet, _ = Wallet.objects.get_or_create(user=self.request.user)
        return wallet


class LedgerPagination(CursorPagination):
    """Stable pages on a growing, newest-first list (no offset scans)."""

    page_size = 30
    ordering = ("-created_at", "-id")


@extend_schema(
    tags=["Wallet"],
    )
class MyLedgerView(generics.ListAPIView):
    """The user's coin history, newest first."""

    serializer_class = WalletTransactionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = LedgerPagination

    def get_queryset(self):
        return WalletTransaction.objects.filter(user=self.request.user)
