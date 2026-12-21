"""App Store Server Notifications V2 and Google Play real-time developer notifications.

Each message is verified, stored once (unique per store message ID) and
applied in Celery. A notification is treated as a prompt: the server reads
the purchase or subscription again from the store and applies that fresh
state, so order and duplicates don't matter.
"""

import base64
import json
import logging
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ...models import StoreNotification, UserSubscription
from . import apple, google, purchases
from .types import StoreUnavailable, VerificationFailed

logger = logging.getLogger(__name__)

# Google oneTimeProductNotification.notificationType
ONE_TIME_PURCHASED, ONE_TIME_CANCELED = 1, 2
# Google voidedPurchaseNotification.productType
VOIDED_SUBSCRIPTION, VOIDED_ONE_TIME = 1, 2


class NotificationError(Exception):
    """The notification can't be applied as sent; stored as failed for review."""


def _ms(value):
    if not value:
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=dt_timezone.utc)


def _store(**fields) -> StoreNotification | None:
    """Save a verified notification and queue it. None when it is a redelivery."""
    from ...tasks import process_store_notification

    try:
        with transaction.atomic():
            row = StoreNotification.objects.create(**fields)
            transaction.on_commit(lambda: process_store_notification.delay(row.pk))
            return row
    except IntegrityError:
        return None


# ---------------------------------------------------------------- receiving


def receive_apple(signed_payload: str) -> StoreNotification | None:
    """Verify and store an Apple notification. Raises VerificationFailed if forged."""
    env_name, decoded = apple.decode_notification(signed_payload)
    data = decoded.data
    return _store(
        store="apple",
        notification_id=str(decoded.notificationUUID),
        notification_type=str(decoded.rawNotificationType or ""),
        subtype=str(decoded.rawSubtype or ""),
        environment=env_name,
        payload={
            "signedPayload": signed_payload,
            "notificationType": decoded.rawNotificationType,
            "subtype": decoded.rawSubtype,
            "signedTransactionInfo": getattr(data, "signedTransactionInfo", None) if data else None,
        },
    )


def decode_pubsub(envelope: dict) -> tuple[str, dict]:
    """(messageId, decoded DeveloperNotification) from a Pub/Sub push body."""
    message = envelope.get("message") or {}
    message_id = str(message.get("messageId") or message.get("message_id") or "")
    try:
        data = json.loads(base64.b64decode(message.get("data") or ""))
    except (ValueError, TypeError) as exc:
        raise VerificationFailed("malformed", "Pub/Sub data is not JSON") from exc
    if not message_id or not isinstance(data, dict):
        raise VerificationFailed("malformed", "Pub/Sub message is incomplete")
    if data.get("packageName") != settings.GOOGLE_PLAY_PACKAGE_NAME:
        raise VerificationFailed("wrong_app", "Notification is for another package")
    return message_id, data


def _google_type(data: dict) -> tuple[str, str]:
    for key in ("oneTimeProductNotification", "subscriptionNotification", "voidedPurchaseNotification"):
        if key in data:
            sub = data[key] or {}
            return key, str(sub.get("notificationType") or sub.get("refundType") or "")
    return ("testNotification" if "testNotification" in data else "unknown"), ""


def receive_google(envelope: dict) -> StoreNotification | None:
    message_id, data = decode_pubsub(envelope)
    kind, subtype = _google_type(data)
    return _store(
        store="google",
        notification_id=message_id,
        notification_type=kind,
        subtype=subtype,
        environment="",
        payload=data,
    )


# ---------------------------------------------------------------- applying


def _apple_subscription(env_name: str, original_transaction_id: str) -> str:
    state = apple.subscription_state(original_transaction_id, env_name)
    outcome = purchases.apply_subscription(state, None)
    return "processed" if outcome.finish else "ignored"


def _apply_apple(row: StoreNotification) -> str:
    payload = row.payload
    ntype = payload.get("notificationType") or ""
    if ntype == "TEST":
        return "ignored"
    signed_tx = payload.get("signedTransactionInfo")
    if not signed_tx:
        return "ignored"  # e.g. summary notifications; nothing per transaction

    tx = apple.decode_transaction(row.environment, signed_tx)
    tx_type = (tx.raw or {}).get("type") or ""

    if tx_type == "Auto-Renewable Subscription":
        if ntype == "REFUND":
            purchases.mark_subscription_refunded(
                store="apple", transaction_id=tx.transaction_id, refunded_at=tx.refunded_at
            )
        _link_user(row, "apple", tx.original_transaction_id)
        return _apple_subscription(row.environment, tx.original_transaction_id)

    if tx_type == "Consumable":
        if ntype == "REFUND":
            done = purchases.refund_coin_purchase(
                store="apple", transaction_id=tx.transaction_id, refunded_at=tx.refunded_at
            )
            return "processed" if done else "ignored"
        if ntype == "REFUND_REVERSED":
            return "processed" if purchases.reverse_refund(store="apple", transaction_id=tx.transaction_id) else "ignored"
        # CONSUMPTION_REQUEST and anything else: logged, nothing to change.
        return "ignored"
    return "ignored"


def _apply_google(row: StoreNotification) -> str:
    data = row.payload
    if "testNotification" in data:
        return "ignored"

    one_time = data.get("oneTimeProductNotification")
    if one_time:
        token, sku = one_time.get("purchaseToken", ""), one_time.get("sku", "")
        ntype = int(one_time.get("notificationType") or 0)
        if ntype == ONE_TIME_CANCELED:
            purchases.cancel_pending(store="google", purchase_token=token)
            return "processed"
        if ntype == ONE_TIME_PURCHASED:
            package = purchases._package("google", sku)
            if package is None:
                raise NotificationError(f"Unknown coin product {sku!r}")
            outcome = purchases.apply_coin_purchase(google.verify_product(sku, token), package, None)
            return "processed" if outcome.status in ("credited", "already_processed", "credited_other_account") else "ignored"
        return "ignored"

    sub = data.get("subscriptionNotification")
    if sub:
        state = google.verify_subscription(sub.get("purchaseToken", ""))
        _link_user(row, "google", state.original_transaction_id)
        outcome = purchases.apply_subscription(state, None)
        return "processed" if outcome.finish else "ignored"

    voided = data.get("voidedPurchaseNotification")
    if voided:
        return apply_voided(voided)
    return "ignored"


def apply_voided(voided: dict) -> str:
    """One voided Google purchase (from a notification or the daily sweep)."""
    token = voided.get("purchaseToken", "")
    order_id = voided.get("orderId", "")
    refunded_at = _ms(voided.get("voidedTimeMillis")) or timezone.now()
    # Notifications name the product type; the voided-purchases list does not.
    product_type = int(voided.get("productType") or 0)

    if product_type == VOIDED_SUBSCRIPTION or (
        not product_type and UserSubscription.objects.filter(store="google", original_transaction_id=token).exists()
    ):
        purchases.mark_subscription_refunded(store="google", transaction_id=order_id, refunded_at=refunded_at)
        try:
            purchases.apply_subscription(google.verify_subscription(token), None)
        except VerificationFailed:
            pass  # token gone: nothing more to update
        return "processed"

    done = purchases.refund_coin_purchase(
        store="google", transaction_id=order_id, purchase_token=token, refunded_at=refunded_at
    )
    return "processed" if done else "ignored"


def _link_user(row: StoreNotification, store: str, original_transaction_id: str) -> None:
    user_id = (
        UserSubscription.objects.filter(store=store, original_transaction_id=original_transaction_id)
        .values_list("user_id", flat=True)
        .first()
    )
    if user_id and row.user_id != user_id:
        row.user_id = user_id


def process(notification_pk: int) -> None:
    """Apply one stored notification. Store outages are re-raised for Celery to retry."""
    with transaction.atomic():
        row = StoreNotification.objects.select_for_update().get(pk=notification_pk)
        if row.status in ("processed", "ignored"):
            return
        try:
            with transaction.atomic():
                handler = _apply_apple if row.store == "apple" else _apply_google
                row.status = handler(row)
                row.error = ""
        except (NotificationError, VerificationFailed) as exc:
            row.status = "failed"
            row.error = str(exc)
            logger.error("Store notification %s failed: %s", row.notification_id, exc)
        row.processed_at = timezone.now()
        row.save(update_fields=["status", "error", "processed_at", "user"])


def sweep_google_voided(days: int = 3) -> int:
    """Backstop for missed notifications: apply every purchase Google voided recently."""
    if not google.is_configured():
        return 0
    start = int((timezone.now().timestamp() - days * 86400) * 1000)
    count = 0
    for voided in google.list_voided(start):
        try:
            if apply_voided(voided) == "processed":
                count += 1
        except StoreUnavailable:
            raise
        except Exception:  # one bad row must not stop the sweep
            logger.exception("Voided purchase %s could not be applied", voided.get("orderId"))
    return count
