from functools import lru_cache

from django.contrib.staticfiles import finders
from django.templatetags.static import static
from rest_framework import serializers
from django.utils.timezone import now
from django.utils import timezone
from ..media_refs import validate_refs
from ..models import Activity, BondcoinPackage, WalletTransaction, Wallet, GiftCategory, VirtualGift, GiftTransaction


# =============================================================================
# BONDCOIN WALLET SERIALIZERS (NEW FROM FIGMA)
# =============================================================================
class BondcoinPackageSerializer(serializers.ModelSerializer):
    class Meta:
        model = BondcoinPackage
        fields = [
            "id",
            "name",
            "bondcoin_amount",
            "price_usd",
            "is_popular",
            "is_active",
            # Store product IDs, so the app can match RevenueCat products.
            "apple_product_id",
            "google_product_id",
        ]


class WalletSerializer(serializers.ModelSerializer):
    total_earnings = serializers.SerializerMethodField()
    earnings_this_month = serializers.SerializerMethodField()
    bondcoin_balance = serializers.IntegerField(source="available_balance", read_only=True)
    currency = serializers.SerializerMethodField()

    class Meta:
        model = Wallet
        fields = [
            "available_balance",
            "locked_balance",
            "bondcoin_balance",
            "coin_debt",
            "total_earnings",
            "earnings_this_month",
            "currency",
            "updated_at",
        ]

    def _earnings(self, obj) -> dict:
        """Bondmaker income only (not purchases or refunds), in one query."""
        if not hasattr(self, "_earnings_cache"):
            from django.db.models import Q, Sum
            from django.utils import timezone

            from ..services.wallet_service import EARNING_KINDS

            now = timezone.now()
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            self._earnings_cache = WalletTransaction.objects.filter(
                user_id=obj.user_id,
                tx_type="credit",
                status="completed",
                payment_method__in=EARNING_KINDS,
            ).aggregate(
                total=Sum("amount"),
                this_month=Sum("amount", filter=Q(created_at__gte=month_start)),
            )
        return self._earnings_cache

    def get_total_earnings(self, obj) -> int:
        return self._earnings(obj)["total"] or 0

    def get_earnings_this_month(self, obj) -> int:
        return self._earnings(obj)["this_month"] or 0

    def get_currency(self, obj) -> str:
        return "BONDCOIN"


class WalletTransactionSerializer(serializers.ModelSerializer):
    # What the entry was for (purchase, match_request, gift_sent, ...); the app
    # turns it into a translated title.
    kind = serializers.CharField(source="payment_method", read_only=True)

    class Meta:
        model = WalletTransaction
        fields = [
            "id",
            "tx_type",
            "kind",
            "amount",
            "payment_method",
            "status",
            "reference_id",
            "created_at",
        ]
        read_only_fields = fields


# =============================================================================
# VIRTUAL GIFTING SERIALIZERS (NEW FROM FIGMA)
# =============================================================================
class SendGiftSerializer(serializers.Serializer):
    receiver_id = serializers.IntegerField(min_value=1)
    gift_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=99, default=1)
    context_type = serializers.ChoiceField(
        choices=["chat", "profile", "live_session", "general"], default="general"
    )
    context_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    message = serializers.CharField(max_length=280, required=False, allow_blank=True)
    # Client-generated (UUID) so a retried tap never charges twice.
    idempotency_key = serializers.CharField(min_length=8, max_length=64)


class ConvertGiftSerializer(serializers.Serializer):
    gift_transaction_id = serializers.IntegerField(min_value=1)


class ReceivedGiftSerializer(serializers.ModelSerializer):
    sender_id = serializers.IntegerField(source="sender.id", read_only=True)
    sender_name = serializers.CharField(source="sender.name", read_only=True)
    gift_name = serializers.CharField(source="gift.name", read_only=True)
    gift_icon = serializers.SerializerMethodField()
    # What converting it would give now (same formula as gift_service).
    coins_if_converted = serializers.SerializerMethodField()

    class Meta:
        model = GiftTransaction
        fields = [
            "id",
            "sender_id",
            "sender_name",
            "gift_name",
            "gift_icon",
            "quantity",
            "total_cost",
            "message",
            "context_type",
            "converted_at",
            "converted_coins",
            "coins_if_converted",
            "created_at",
        ]
        read_only_fields = fields

    def get_gift_icon(self, obj) -> str | None:
        return gift_icon_url(obj.gift, self.context.get("request"))

    def get_coins_if_converted(self, obj) -> int | None:
        if obj.converted_at is not None:
            return None
        percent = self.context.get("gift_conversion_percent")
        if percent is None:
            from ..models import PlatformSettings

            percent = PlatformSettings.current().gift_conversion_percent
        return obj.total_cost * percent // 100


class GiftCategorySerializer(serializers.ModelSerializer):
    """Serializer for gift categories"""

    class Meta:
        model = GiftCategory
        fields = [
            "id",
            "name",
            "display_name",
            "description",
            "icon_url",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


@lru_cache(maxsize=256)
def _bundled_gift_icon(slug: str) -> str | None:
    """Static path of the image shipped for a seeded gift, if there is one."""
    path = f"gifts/{slug}.png"
    return path if finders.find(path) else None


def gift_icon_url(gift, request) -> str | None:
    """
    The uploaded image (an r2:// reference the renderer signs), else the image
    bundled for the gift's slug, else None (the app shows a placeholder).
    """
    if gift.icon_url:
        return gift.icon_url
    path = _bundled_gift_icon(gift.slug) if gift.slug else None
    if path is None:
        return None
    url = static(path)
    return request.build_absolute_uri(url) if request else url


class GiftCatalogItemSerializer(serializers.ModelSerializer):
    """One gift as the app's gift sheet shows it."""

    icon_url = serializers.SerializerMethodField()

    class Meta:
        model = VirtualGift
        fields = ["id", "slug", "name", "icon_url", "cost_bondcoins", "is_popular"]
        read_only_fields = fields

    def get_icon_url(self, obj) -> str | None:
        return gift_icon_url(obj, self.context.get("request"))


class GiftCatalogCategorySerializer(serializers.ModelSerializer):
    """A tab of the gift sheet with its active gifts (prefetched as `active_gifts`)."""

    gifts = GiftCatalogItemSerializer(source="active_gifts", many=True, read_only=True)

    class Meta:
        model = GiftCategory
        fields = ["id", "name", "display_name", "gifts"]
        read_only_fields = fields


class AdminGiftSerializer(serializers.ModelSerializer):
    """Catalog editing for the admin app. `icon_url` takes a gift_icon upload ref."""

    category_name = serializers.CharField(source="category.display_name", read_only=True)
    icon_url = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    image = serializers.SerializerMethodField()
    times_sent = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = VirtualGift
        fields = [
            "id",
            "slug",
            "name",
            "category",
            "category_name",
            "description",
            "icon_url",
            "image",
            "cost_bondcoins",
            "is_popular",
            "is_active",
            "sort_order",
            "times_sent",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "category_name", "image", "times_sent", "created_at", "updated_at"]

    def get_image(self, obj) -> str | None:
        return gift_icon_url(obj, self.context.get("request"))

    def validate_cost_bondcoins(self, value):
        if value < 1:
            raise serializers.ValidationError("A gift must cost at least 1 coin.")
        return value

    def validate_icon_url(self, value):
        if not value:
            return None
        existing = self.instance.icon_url if self.instance else None
        return validate_refs(
            value,
            owner=self.context["request"].user,
            purposes={"gift_icon"},
            existing=existing,
        )


class VirtualGiftSerializer(serializers.ModelSerializer):
    """Serializer for virtual gifts"""

    category_name = serializers.CharField(
        source="category.display_name", read_only=True
    )
    icon_url = serializers.SerializerMethodField()

    class Meta:
        model = VirtualGift
        fields = [
            "id",
            "name",
            "category",
            "category_name",
            "description",
            "icon_url",
            "cost_bondcoins",
            "is_popular",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_icon_url(self, obj) -> str | None:
        return gift_icon_url(obj, self.context.get("request"))


class GiftTransactionSerializer(serializers.ModelSerializer):
    """Serializer for gift transactions"""

    sender_name = serializers.CharField(source="sender.name", read_only=True)
    recipient_name = serializers.CharField(source="recipient.name", read_only=True)
    gift_name = serializers.CharField(source="gift.name", read_only=True)
    gift_icon = serializers.URLField(source="gift.icon_url", read_only=True)

    class Meta:
        model = GiftTransaction
        fields = [
            "id",
            "sender",
            "sender_name",
            "recipient",
            "recipient_name",
            "gift",
            "gift_name",
            "gift_icon",
            "quantity",
            "total_cost",
            "context_type",
            "context_id",
            "status",
            "message",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "sender",
            "sender_name",
            "recipient_name",
            "gift_name",
            "gift_icon",
            "total_cost",
            "created_at",
            "updated_at",
        ]


class GiftTransactionCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating gift transactions"""

    class Meta:
        model = GiftTransaction
        fields = [
            "recipient",
            "gift",
            "quantity",
            "context_type",
            "context_id",
            "message",
        ]

    def create(self, validated_data):
        """Create gift transaction with current user as sender"""
        request = self.context.get("request")
        if request and request.user.is_authenticated:
            validated_data["sender"] = request.user

        # Calculate total cost
        gift = validated_data["gift"]
        quantity = validated_data.get("quantity", 1)
        validated_data["total_cost"] = gift.cost_bondcoins * quantity

        # Create Bondcoin transaction for the gift
        bondcoin_transaction = WalletTransaction.objects.create(
            user=validated_data["sender"],
            transaction_type="gift_sent",
            amount=-validated_data["total_cost"],
            gift=gift,
            description=f"Gift sent: {gift.name}",
            status="completed",
        )

        # Create Activity Log
        Activity.objects.create(
            actor=request.user,
            action="gift_sent",
            recipient=validated_data["recipient"],
            metadata={
                "gift_id": gift.id,
                "gift_name": gift.name,
                "quantity": quantity,
            },
        )
        validated_data["bondcoin_transaction"] = bondcoin_transaction

        return super().create(validated_data)
