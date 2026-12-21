"""Turn a verified store transaction into coins or a subscription, exactly once.

The app, Apple's notifications and Google's notifications all end up here.
Rules:
- Only data verified with the store is used (types.VerifiedPurchase /
  SubscriptionState). The app never supplies a coin amount or a status.
- Coins come from our catalog: BondcoinPackage.bondcoin_amount x quantity.
- One StorePurchase row per store transaction, locked while it is changed,
  and the wallet credit uses the ledger's unique idempotency key
  "purchase:<store>:<transaction id>", so replays and concurrent calls can
  never credit twice.
- Coins go to the account the store record names (the store account token).
  If someone else's session syncs it, the owner still gets them.
- A refund takes back what is left of the coins and records the rest as
  coin debt (wallet_service.claw_back). Balances never go negative.
"""

import hashlib
import logging
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ...models import (
    BondcoinPackage,
    RevenueRecord,
    StoreAccount,
    StorePurchase,
    SubscriptionPlan,
    User,
    UserSubscription,
)
from .. import subscription_service, wallet_service
from . import apple, google
from .types import StoreUnavailable, SubscriptionState, VerificationFailed, VerifiedPurchase

logger = logging.getLogger(__name__)

PLATFORM_STORE = {"ios": "apple", "android": "google"}

# Final rejections where finishing the transaction in the app is right:
# nothing will ever be credited for it, and leaving it open helps nobody.
FINAL_CODES = {"sandbox_not_allowed", "refunded", "cancelled"}


@dataclass(frozen=True)
class Outcome:
    """What happened to one submitted purchase, as the app needs to know it.

    `finish`: the app may now finish / consume the store transaction.
    """

    status: str
    finish: bool
    kind: str = ""
    product_id: str = ""
    transaction_id: str = ""
    coins: int = 0
    detail: str = ""

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "finish": self.finish,
            "kind": self.kind,
            "product_id": self.product_id,
            "transaction_id": self.transaction_id,
            "coins": self.coins,
            "detail": self.detail,
        }


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest() if token else ""


def account_token_for(user) -> str:
    account, _ = StoreAccount.objects.get_or_create(user=user)
    return str(account.token)


def _owner(account_token: str | None, fallback):
    """The account the store says paid; the fallback when it names none we know."""
    if account_token:
        user = (
            User.objects.filter(store_account__token=account_token.lower()).first()
            if _is_uuid(account_token)
            else None
        )
        if user is not None:
            return user
        logger.warning("Store purchase names unknown account token %s", account_token)
    return fallback


def _is_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _package(store: str, product_id: str) -> BondcoinPackage | None:
    field = "apple_product_id" if store == "apple" else "google_product_id"
    return BondcoinPackage.objects.filter(**{field: product_id}).first()


# ---------------------------------------------------------------- entry point


def submit(submitter, *, platform: str, product_id: str, transaction_id: str = "",
           purchase_token: str = "") -> Outcome:
    """Verify one purchase the app reports and apply it. Never raises for store errors."""
    store = PLATFORM_STORE[platform]
    try:
        if store == "apple":
            return _submit_apple(submitter, transaction_id)
        return _submit_google(submitter, product_id, purchase_token)
    except VerificationFailed as exc:
        logger.info("Store purchase rejected (%s): %s", exc.code, exc)
        return Outcome(
            status="rejected", finish=exc.code in FINAL_CODES, product_id=product_id,
            transaction_id=transaction_id, detail=exc.code,
        )
    except StoreUnavailable as exc:
        logger.warning("Store purchase not verified yet: %s", exc)
        return Outcome(status="retry", finish=False, product_id=product_id,
                       transaction_id=transaction_id, detail="store_unavailable")


def _submit_apple(submitter, transaction_id: str) -> Outcome:
    if not transaction_id:
        raise VerificationFailed("missing_transaction_id")
    purchase = apple.verify_transaction(transaction_id)

    package = _package("apple", purchase.product_id)
    if package is not None:
        return apply_coin_purchase(purchase, package, submitter)

    plan = subscription_service.plan_for_product("apple", purchase.product_id)
    if plan is not None:
        state = apple.subscription_state(purchase.original_transaction_id, purchase.environment)
        return apply_subscription(state, submitter)
    return _unknown_product(purchase.product_id, purchase.transaction_id)


def _submit_google(submitter, product_id: str, purchase_token: str) -> Outcome:
    if not purchase_token or not product_id:
        raise VerificationFailed("missing_purchase_token")

    if subscription_service.plan_for_product("google", product_id) is not None:
        return apply_subscription(google.verify_subscription(purchase_token), submitter)

    package = _package("google", product_id)
    if package is None:
        return _unknown_product(product_id, "")
    return apply_coin_purchase(google.verify_product(product_id, purchase_token), package, submitter)


def _unknown_product(product_id: str, transaction_id: str) -> Outcome:
    # Our catalog is missing a product the store sold: keep the transaction
    # open so it is credited once the catalog is fixed (admin is alerted).
    logger.error("Store sold product %r that is not in the Bondah catalog", product_id)
    return Outcome(status="retry", finish=False, product_id=product_id,
                   transaction_id=transaction_id, detail="unknown_product")


# ---------------------------------------------------------------- coins


def _lock_coin_row(purchase: VerifiedPurchase) -> tuple[StorePurchase, bool]:
    """Find or create the StorePurchase row for this transaction, row-locked."""
    t_hash = token_hash(purchase.purchase_token)
    lookups = []
    if purchase.transaction_id:
        lookups.append({"store": purchase.store, "transaction_id": purchase.transaction_id})
    if t_hash:
        lookups.append({"store": purchase.store, "kind": "coins", "token_hash": t_hash})

    for lookup in lookups:
        row = StorePurchase.objects.select_for_update().filter(**lookup).first()
        if row is not None:
            return row, False
    try:
        with transaction.atomic():
            row = StorePurchase.objects.create(
                store=purchase.store,
                kind="coins",
                product_id=purchase.product_id,
                transaction_id=purchase.transaction_id,
                original_transaction_id=purchase.original_transaction_id,
                purchase_token=purchase.purchase_token,
                token_hash=t_hash,
                environment=purchase.environment,
            )
        return StorePurchase.objects.select_for_update().get(pk=row.pk), True
    except IntegrityError:
        # A concurrent request created it first.
        for lookup in lookups:
            row = StorePurchase.objects.select_for_update().filter(**lookup).first()
            if row is not None:
                return row, False
        raise


def _revenue_usd(row: StorePurchase, package: BondcoinPackage) -> Decimal:
    if row.price_source == "store" and row.currency == "USD" and row.price_amount is not None:
        return row.price_amount
    return (package.price_usd * row.quantity).quantize(Decimal("0.01"))


def _record_revenue(row: StorePurchase, package: BondcoinPackage, user) -> None:
    if row.environment != "production":
        return  # sandbox money is not revenue
    gross = _revenue_usd(row, package)
    fee = (gross * Decimal(str(settings.IAP_STORE_FEE_RATE))).quantize(Decimal("0.01"))
    RevenueRecord.objects.get_or_create(
        transaction_id=f"{row.store}:{row.transaction_id}",
        defaults={
            "user": user,
            "store": row.store,
            "product_id": row.product_id,
            "amount_usd": gross,
            "store_fee_usd": fee,
            "net_revenue_usd": gross - fee,
            "coins_awarded": row.coins,
        },
    )


def apply_coin_purchase(purchase: VerifiedPurchase, package: BondcoinPackage, submitter) -> Outcome:
    now = timezone.now()
    owner = _owner(purchase.account_token, submitter)
    base = dict(kind="coins", product_id=purchase.product_id, transaction_id=purchase.transaction_id)

    with transaction.atomic():
        row, _ = _lock_coin_row(purchase)

        # Facts from the store, refreshed on every verification.
        row.package = package
        row.product_id = purchase.product_id
        row.environment = purchase.environment
        row.quantity = purchase.quantity
        row.coins = package.bondcoin_amount * purchase.quantity
        row.account_token = purchase.account_token if _is_uuid(purchase.account_token or "") else None
        row.transaction_id = row.transaction_id or purchase.transaction_id
        row.original_transaction_id = row.original_transaction_id or purchase.original_transaction_id
        row.purchased_at = purchase.purchased_at or row.purchased_at
        row.verified_at = now
        row.verification_status = "verified"
        if purchase.price_amount is not None:
            row.price_amount, row.currency, row.price_source = (
                purchase.price_amount, purchase.currency, "store",
            )
        elif row.price_amount is None:
            row.price_amount = package.price_usd * purchase.quantity
            row.currency, row.price_source = "USD", "catalog"
        if row.user_id is None:
            row.user = owner
        if row.submitted_by_id is None and submitter is not None:
            row.submitted_by = submitter

        if purchase.environment == "sandbox" and not settings.IAP_ALLOW_SANDBOX:
            row.status, row.failure_reason = "rejected", "sandbox_not_allowed"
            row.save()
            return Outcome(status="rejected", finish=True, detail="sandbox_not_allowed", **base)

        if purchase.state == "pending":
            row.status = "pending"
            row.save()
            return Outcome(status="pending", finish=False, **base)

        if purchase.state in ("cancelled", "refunded"):
            row.save()
            if row.ledger_transaction_id:
                _apply_refund_locked(row, refunded_at=purchase.refunded_at or now)
                return Outcome(status="refunded", finish=True, **base)
            row.status = "cancelled"
            row.failure_reason = purchase.state
            row.save(update_fields=["status", "failure_reason", "updated_at"])
            return Outcome(status="rejected", finish=True, detail=purchase.state, **base)

        if row.ledger_transaction_id:
            row.save()
            _schedule_consume(row, purchase)
            return Outcome(status="already_processed", finish=True, coins=row.coins, **base)

        if row.user is None:
            # Server-side notification for a purchase with no known account:
            # the app's own sync will credit it to the signed-in user.
            row.save()
            raise VerificationFailed("unknown_account", "No Bondah account for this purchase")

        idempotency_key = f"purchase:{row.store}:{row.transaction_id or 'token:' + row.token_hash}"
        result = wallet_service.credit_purchase(
            row.user, row.coins, idempotency_key=idempotency_key, reference_id=row.transaction_id,
        )
        row.ledger_transaction = result.transaction
        row.status = "completed"
        row.failure_reason = ""
        row.save()
        _record_revenue(row, package, row.user)
        _schedule_consume(row, purchase)

    to_other = submitter is not None and row.user_id != submitter.id
    return Outcome(
        status="credited_other_account" if to_other else "credited",
        finish=True,
        coins=0 if to_other else row.coins,
        **base,
    )


def _schedule_consume(row: StorePurchase, purchase: VerifiedPurchase) -> None:
    if row.store != "google" or row.consumed_at or not purchase.needs_consume:
        return
    from ...tasks import consume_google_purchase

    transaction.on_commit(lambda: consume_google_purchase.delay(row.pk))


def consume(row_pk: int) -> None:
    """Consume a credited Google purchase (called from Celery)."""
    row = StorePurchase.objects.get(pk=row_pk)
    if row.consumed_at or row.store != "google" or row.status != "completed":
        return
    try:
        google.consume_product(row.product_id, row.purchase_token)
    except VerificationFailed:
        pass  # already consumed (e.g. by the app) or gone: nothing left to do
    StorePurchase.objects.filter(pk=row.pk).update(consumed_at=timezone.now())


# ---------------------------------------------------------------- refunds


def _apply_refund_locked(row: StorePurchase, *, refunded_at) -> None:
    """Take back a refunded coin purchase. `row` must be locked."""
    if row.refund_status == "refunded":
        return
    if row.user_id and row.coins:
        shortfall = wallet_service.claw_back(
            row.user, row.coins,
            idempotency_key=f"store_refund:{row.store}:{row.transaction_id or row.token_hash}",
            reference_id=row.transaction_id,
        )
        if shortfall:
            logger.warning("Store refund left user %s with %s coins of debt", row.user_id, shortfall)
    row.refund_status = "refunded"
    row.refunded_at = refunded_at
    row.save(update_fields=["refund_status", "refunded_at", "updated_at"])


def refund_coin_purchase(*, store: str, transaction_id: str = "", purchase_token: str = "",
                         refunded_at=None) -> bool:
    """Refund by transaction ID or Google token. False when we never credited it."""
    with transaction.atomic():
        qs = StorePurchase.objects.select_for_update().filter(store=store, kind="coins")
        row = None
        if transaction_id:
            row = qs.filter(transaction_id=transaction_id).first()
        if row is None and purchase_token:
            row = qs.filter(token_hash=token_hash(purchase_token)).first()
        if row is None or not row.ledger_transaction_id:
            return False
        _apply_refund_locked(row, refunded_at=refunded_at or timezone.now())
    return True


def reverse_refund(*, store: str, transaction_id: str) -> bool:
    """Apple REFUND_REVERSED: the customer keeps paying, so the coins come back."""
    with transaction.atomic():
        row = (
            StorePurchase.objects.select_for_update()
            .filter(store=store, kind="coins", transaction_id=transaction_id)
            .first()
        )
        if row is None or row.refund_status != "refunded" or not row.user_id:
            return False
        # credit_purchase pays off coin debt first, undoing the refund's debt.
        wallet_service.credit_purchase(
            row.user, row.coins,
            idempotency_key=f"refund_reversed:{store}:{transaction_id}",
            reference_id=transaction_id,
        )
        row.refund_status = "reversed"
        row.save(update_fields=["refund_status", "updated_at"])
    return True


def mark_subscription_refunded(*, store: str, transaction_id: str, refunded_at=None) -> None:
    StorePurchase.objects.filter(
        store=store, kind="subscription", transaction_id=transaction_id
    ).exclude(refund_status="refunded").update(
        refund_status="refunded", refunded_at=refunded_at or timezone.now(), updated_at=timezone.now()
    )


def cancel_pending(*, store: str, purchase_token: str) -> None:
    StorePurchase.objects.filter(
        store=store, kind="coins", token_hash=token_hash(purchase_token), status="pending"
    ).update(status="cancelled", failure_reason="pending_cancelled", updated_at=timezone.now())


# ---------------------------------------------------------------- subscriptions


def subscription_owner(state: SubscriptionState, fallback):
    existing = (
        UserSubscription.objects.filter(
            store=state.store, original_transaction_id=state.original_transaction_id
        )
        .values_list("user_id", flat=True)
        .first()
    )
    if existing:
        return User.objects.get(pk=existing)
    return _owner(state.account_token, fallback)


def apply_subscription(state: SubscriptionState, submitter) -> Outcome:
    base = dict(kind="subscription", product_id=state.product_id,
                transaction_id=state.latest_transaction_id)
    if state.environment == "sandbox" and not settings.IAP_ALLOW_SANDBOX:
        return Outcome(status="rejected", finish=True, detail="sandbox_not_allowed", **base)

    plan: SubscriptionPlan | None = subscription_service.plan_for_product(state.store, state.product_id)
    if plan is None:
        return _unknown_product(state.product_id, state.latest_transaction_id)
    if state.pending:
        return Outcome(status="pending", finish=False, **base)

    owner = subscription_owner(state, submitter)
    if owner is None:
        raise VerificationFailed("unknown_account", "No Bondah account for this subscription")

    now = timezone.now()
    with transaction.atomic():
        sub = subscription_service.apply_store_state(owner, plan, state)
        if state.latest_transaction_id:
            row, _ = StorePurchase.objects.get_or_create(
                store=state.store,
                transaction_id=state.latest_transaction_id,
                defaults={
                    "kind": "subscription",
                    "product_id": state.product_id,
                    "plan": plan,
                    "user": owner,
                    "submitted_by": submitter,
                    "original_transaction_id": state.original_transaction_id,
                    "purchase_token": state.original_transaction_id if state.store == "google" else "",
                    "token_hash": token_hash(state.original_transaction_id) if state.store == "google" else "",
                    "account_token": state.account_token if _is_uuid(state.account_token or "") else None,
                    "environment": state.environment,
                    "price_amount": state.price_amount if state.price_amount is not None else plan.price_usd,
                    "currency": state.currency if state.price_amount is not None else "USD",
                    "price_source": "store" if state.price_amount is not None else "catalog",
                    "status": "completed",
                    "purchased_at": state.purchased_at,
                    "verified_at": now,
                },
            )
            if state.revoked and row.refund_status != "refunded":
                row.refund_status, row.refunded_at = "refunded", now
                row.save(update_fields=["refund_status", "refunded_at", "updated_at"])

        if state.store == "google" and state.needs_acknowledge and state.active:
            from ...tasks import acknowledge_google_subscription

            transaction.on_commit(
                lambda: acknowledge_google_subscription.delay(state.product_id, state.original_transaction_id)
            )

    active = sub is not None and sub.status == "active"
    return Outcome(status="subscription_active" if active else "subscription_inactive", finish=True, **base)
