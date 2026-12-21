from rest_framework import serializers

from ..models import StorePurchase

PRODUCT_ID = r"^[A-Za-z0-9._]{1,120}$"

MAX_SYNC_ITEMS = 25


class SubmitPurchaseSerializer(serializers.Serializer):
    """One store transaction to verify. Identifies it; never says what it is worth.

    iOS: transaction_id (StoreKit transaction ID). The server reads the
    transaction from Apple. Android: product_id and purchase_token.
    """

    platform = serializers.ChoiceField(choices=["ios", "android"])
    product_id = serializers.RegexField(PRODUCT_ID, required=False, allow_blank=True, default="")
    transaction_id = serializers.RegexField(r"^[0-9]{1,32}$", required=False, allow_blank=True, default="")
    purchase_token = serializers.CharField(required=False, allow_blank=True, default="", max_length=2048)

    def validate(self, attrs):
        if attrs["platform"] == "ios" and not attrs["transaction_id"]:
            raise serializers.ValidationError({"transaction_id": "Required on iOS."})
        if attrs["platform"] == "android":
            if not attrs["purchase_token"]:
                raise serializers.ValidationError({"purchase_token": "Required on Android."})
            if not attrs["product_id"]:
                raise serializers.ValidationError({"product_id": "Required on Android."})
        return attrs


class SyncPurchasesSerializer(serializers.Serializer):
    purchases = SubmitPurchaseSerializer(many=True, allow_empty=True)

    def validate_purchases(self, value):
        if len(value) > MAX_SYNC_ITEMS:
            raise serializers.ValidationError(f"At most {MAX_SYNC_ITEMS} purchases per request.")
        return value


class StorePurchaseSerializer(serializers.ModelSerializer):
    """A user's own purchase history. Purchase tokens are never returned."""

    class Meta:
        model = StorePurchase
        fields = [
            "id",
            "store",
            "kind",
            "product_id",
            "transaction_id",
            "quantity",
            "coins",
            "price_amount",
            "currency",
            "status",
            "refund_status",
            "environment",
            "purchased_at",
            "created_at",
        ]
        read_only_fields = fields
