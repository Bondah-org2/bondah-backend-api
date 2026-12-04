"""Sending virtual gifts and converting received gifts into coins.

The catalog (VirtualGift) is never modified here. Each send creates its own
GiftTransaction, paid for through the coin ledger in the same transaction.
"""

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, IntegerField, Q, Sum
from django.utils import timezone

from ..models import Activity, GiftTransaction, PlatformSettings, User, UserMatch, VirtualGift
from . import wallet_service

MAX_GIFT_QUANTITY = 99

_CATALOG_VERSION_KEY = "gift_catalog:version"


def catalog_cache_key(base_url: str) -> str:
    """Cache key for the serialized catalog, changed by invalidate_catalog_cache()."""
    version = cache.get_or_set(_CATALOG_VERSION_KEY, 1, timeout=None)
    return f"gift_catalog:{version}:{base_url}"


def invalidate_catalog_cache() -> None:
    """Called whenever a gift or category changes (see signals)."""
    try:
        cache.incr(_CATALOG_VERSION_KEY)
    except ValueError:
        cache.set(_CATALOG_VERSION_KEY, 1, timeout=None)


def _is_blocked(user_a, user_b) -> bool:
    return UserMatch.objects.filter(
        Q(user1=user_a, user2=user_b) | Q(user1=user_b, user2=user_a),
        status="blocked",
    ).exists()


def send_gift(
    sender,
    *,
    recipient_id: int,
    gift_id: int,
    idempotency_key: str,
    quantity: int = 1,
    context_type: str = "general",
    context_id=None,
    message: str = "",
) -> tuple[GiftTransaction, bool]:
    """Charge the sender and record the gift. Returns (gift_transaction, created)."""
    if not 1 <= quantity <= MAX_GIFT_QUANTITY:
        raise ValidationError("Invalid gift quantity.")
    if recipient_id == sender.id:
        raise ValidationError("You can't send a gift to yourself.")

    recipient = User.objects.filter(id=recipient_id, is_active=True).first()
    if recipient is None:
        raise ValidationError("Recipient not found.")
    if _is_blocked(sender, recipient):
        raise ValidationError("You can't send a gift to this user.")

    gift = VirtualGift.objects.filter(id=gift_id, is_active=True).first()
    if gift is None:
        raise ValidationError("Gift not found.")

    total_cost = gift.cost_bondcoins * quantity
    ledger_key = f"gift_send:{sender.id}:{idempotency_key}"

    with transaction.atomic():
        result = wallet_service.debit(
            sender,
            total_cost,
            kind="gift_sent",
            idempotency_key=ledger_key,
            reference_id=f"gift:{gift.id}",
        )
        if not result.created:
            # Same request retried: hand back the gift it already created.
            return GiftTransaction.objects.get(bondcoin_transaction=result.transaction), False

        gift_tx = GiftTransaction.objects.create(
            sender=sender,
            recipient=recipient,
            gift=gift,
            quantity=quantity,
            total_cost=total_cost,
            bondcoin_transaction=result.transaction,
            context_type=context_type,
            context_id=context_id,
            message=message or None,
            status="sent",
        )
        Activity.objects.create(
            actor=sender,
            recipient=recipient,
            action="gift_sent",
            metadata={"gift_id": gift.id, "gift_name": gift.name, "quantity": quantity},
        )
    return gift_tx, True


def convert_gift_to_coins(user, *, gift_transaction_id: int) -> GiftTransaction:
    """Turn a received gift into coins at the admin-set rate. Each gift converts once."""
    percent = PlatformSettings.current().gift_conversion_percent

    with transaction.atomic():
        gift_tx = (
            GiftTransaction.objects.select_for_update()
            .filter(id=gift_transaction_id, recipient=user)
            .first()
        )
        if gift_tx is None:
            raise ValidationError("Gift not found.")
        if gift_tx.converted_at is not None:
            raise ValidationError("This gift has already been converted.")

        coins = gift_tx.total_cost * percent // 100
        if coins > 0:
            wallet_service.credit(
                user,
                coins,
                kind="gift_converted",
                idempotency_key=f"gift_convert:{gift_tx.id}",
                reference_id=f"gift_tx:{gift_tx.id}",
            )

        gift_tx.converted_at = timezone.now()
        gift_tx.converted_coins = coins
        gift_tx.status = "received"
        gift_tx.save(update_fields=["converted_at", "converted_coins", "status", "updated_at"])
    return gift_tx


def _coins_expression(percent: int):
    """coins_if_converted in SQL: integer division, so each gift rounds down."""
    return F("total_cost") * percent / 100


def redeemable_gifts(user) -> dict:
    """Every gift in the catalog with how many the user can redeem, and for how much.

    Gifts taken out of the catalog stay listed while the user still owns one.
    Two queries, whatever the number of gifts received.
    """
    percent = PlatformSettings.current().gift_conversion_percent
    owned = {
        row["gift_id"]: row
        for row in GiftTransaction.objects.filter(recipient=user, converted_at__isnull=True)
        .order_by()
        .values("gift_id")
        .annotate(
            owned=Sum("quantity"),
            coins=Sum(_coins_expression(percent), output_field=IntegerField()),
        )
    }
    gifts = list(
        VirtualGift.objects.filter(
            Q(is_active=True, category__is_active=True) | Q(id__in=list(owned))
        ).order_by("category__sort_order", "category_id", "sort_order", "cost_bondcoins", "id")
    )
    for gift in gifts:
        row = owned.get(gift.id)
        gift.owned = row["owned"] if row else 0
        gift.coins = row["coins"] if row else 0
    return {"total_coins": sum(row["coins"] for row in owned.values()), "gifts": gifts}


def redeem_gifts(user, *, gift_id: int | None = None) -> tuple[int, int]:
    """Convert every unconverted gift (or every one of one kind) into coins.

    Returns (gifts converted, coins credited). The rows are locked first, so
    two requests at once can't pay for the same gift twice.
    """
    percent = PlatformSettings.current().gift_conversion_percent

    with transaction.atomic():
        pending = GiftTransaction.objects.filter(recipient=user, converted_at__isnull=True)
        if gift_id is not None:
            pending = pending.filter(gift_id=gift_id)
        rows = list(
            pending.select_for_update().order_by("id").values_list("id", "total_cost", "quantity")
        )
        if not rows:
            raise ValidationError("You have no gifts to redeem.")

        coins = sum(total_cost * percent // 100 for _, total_cost, _ in rows)
        if coins > 0:
            # A gift converts once, so the first one's key is free and unique.
            wallet_service.credit(
                user,
                coins,
                kind="gift_converted",
                idempotency_key=f"gift_convert:{rows[0][0]}",
                reference_id=f"gift_tx:{rows[0][0]}",
            )

        now = timezone.now()
        GiftTransaction.objects.filter(id__in=[row[0] for row in rows]).update(
            converted_at=now,
            converted_coins=_coins_expression(percent),
            status="received",
            updated_at=now,
        )
    return sum(quantity for _, _, quantity in rows), coins
