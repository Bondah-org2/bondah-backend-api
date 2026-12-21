"""App Store Server API and signed-data verification (Apple's official library).

A transaction is read from Apple's App Store Server API by its ID, and the
signed transaction Apple returns is verified against Apple's root
certificate, our bundle ID, app Apple ID and environment. The app only tells
us which transaction ID to look up.
"""

import base64
import functools
import json
import logging
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings

from .types import StoreUnavailable, SubscriptionState, VerificationFailed, VerifiedPurchase

logger = logging.getLogger(__name__)

CERT_DIR = Path(__file__).resolve().parent / "certs"

# App Store Server API error codes that mean "no such transaction here".
NOT_FOUND_CODES = {4040010, 4000006, 4040005}

# Subscription status values (App Store Server API "status").
ACTIVE, EXPIRED, BILLING_RETRY, GRACE_PERIOD, REVOKED = 1, 2, 3, 4, 5


def is_configured() -> bool:
    return bool(
        settings.APPLE_IAP_KEY_ID
        and settings.APPLE_IAP_ISSUER_ID
        and (settings.APPLE_IAP_PRIVATE_KEY or settings.APPLE_IAP_PRIVATE_KEY_PATH)
    )


def environments() -> list[str]:
    """Environments to look in, production first (Apple's recommended order)."""
    return ["production", "sandbox"] if settings.IAP_ALLOW_SANDBOX else ["production"]


def _env(name: str):
    from appstoreserverlibrary.models.Environment import Environment

    return Environment.PRODUCTION if name == "production" else Environment.SANDBOX


@functools.lru_cache(maxsize=1)
def _root_certificates() -> tuple[bytes, ...]:
    certs = tuple(p.read_bytes() for p in sorted(CERT_DIR.glob("*.cer")))
    if not certs:
        raise StoreUnavailable("Apple root certificates are missing")
    return certs


def _private_key() -> bytes:
    if settings.APPLE_IAP_PRIVATE_KEY:
        return settings.APPLE_IAP_PRIVATE_KEY.replace("\\n", "\n").encode()
    return Path(settings.APPLE_IAP_PRIVATE_KEY_PATH).read_bytes()


@functools.lru_cache(maxsize=4)
def _client(env_name: str):
    if not is_configured():
        raise StoreUnavailable("App Store Server API key is not configured")
    from appstoreserverlibrary.api_client import AppStoreServerAPIClient

    return AppStoreServerAPIClient(
        _private_key(),
        settings.APPLE_IAP_KEY_ID,
        settings.APPLE_IAP_ISSUER_ID,
        settings.APPLE_BUNDLE_ID,
        _env(env_name),
    )


@functools.lru_cache(maxsize=4)
def _verifier(env_name: str):
    from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier

    app_apple_id = None
    if env_name == "production":
        if not settings.APPLE_APP_APPLE_ID:
            raise StoreUnavailable("APPLE_APP_APPLE_ID is required to verify production data")
        app_apple_id = int(settings.APPLE_APP_APPLE_ID)
    return SignedDataVerifier(
        list(_root_certificates()),
        settings.APPLE_IAP_ONLINE_CHECKS,
        _env(env_name),
        settings.APPLE_BUNDLE_ID,
        app_apple_id,
    )


def _verify(env_name: str, method: str, signed: str):
    """Run one SignedDataVerifier method, mapping its errors."""
    from appstoreserverlibrary.signed_data_verifier import VerificationException, VerificationStatus

    try:
        return getattr(_verifier(env_name), method)(signed)
    except VerificationException as exc:
        status = getattr(exc, "status", None)
        if status == VerificationStatus.RETRYABLE_VERIFICATION_FAILURE:
            raise StoreUnavailable("Apple certificate check could not complete") from exc
        reason = {
            VerificationStatus.INVALID_APP_IDENTIFIER: "wrong_app",
            VerificationStatus.INVALID_ENVIRONMENT: "wrong_environment",
        }.get(status, "invalid_signature")
        raise VerificationFailed(reason, f"Apple signed data rejected: {status}") from exc


def _api(env_name: str, method: str, *args):
    """Call the App Store Server API. Returns None when the ID is unknown there."""
    from appstoreserverlibrary.api_client import APIException

    try:
        return getattr(_client(env_name), method)(*args)
    except APIException as exc:
        code = getattr(exc, "raw_api_error", None)
        if code in NOT_FOUND_CODES:
            return None
        http = getattr(exc, "http_status_code", 0)
        logger.warning("App Store Server API %s failed: http %s code %s", method, http, code)
        if http in (400, 404) and code is not None:
            raise VerificationFailed("transaction_not_found", f"Apple error {code}") from exc
        raise StoreUnavailable(f"App Store Server API answered {http}") from exc
    except (OSError, TimeoutError) as exc:
        raise StoreUnavailable(f"App Store unreachable: {exc}") from exc


def _ms(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=dt_timezone.utc)


def _env_name(raw) -> str:
    return "sandbox" if str(raw or "").lower() == "sandbox" else "production"


def _price(tx) -> Decimal | None:
    price = getattr(tx, "price", None)
    if price is None:
        return None
    # Apple reports milliunits of the currency.
    return (Decimal(int(price)) / Decimal(1000)).quantize(Decimal("0.01"))


def _to_purchase(tx) -> VerifiedPurchase:
    revoked_at = _ms(getattr(tx, "revocationDate", None))
    return VerifiedPurchase(
        store="apple",
        product_id=tx.productId or "",
        transaction_id=str(tx.transactionId or ""),
        original_transaction_id=str(tx.originalTransactionId or tx.transactionId or ""),
        environment=_env_name(getattr(tx, "rawEnvironment", None)),
        state="refunded" if revoked_at else "purchased",
        purchased_at=_ms(tx.purchaseDate),
        quantity=max(1, int(getattr(tx, "quantity", None) or 1)),
        account_token=(str(tx.appAccountToken).lower() if getattr(tx, "appAccountToken", None) else None),
        price_amount=_price(tx),
        currency=getattr(tx, "currency", None) or "",
        refunded_at=revoked_at,
        raw={"type": getattr(tx, "rawType", None), "environment": getattr(tx, "rawEnvironment", None)},
    )


def decode_transaction(env_name: str, signed: str) -> VerifiedPurchase:
    return _to_purchase(_verify(env_name, "verify_and_decode_signed_transaction", signed))


def verify_transaction(transaction_id: str) -> VerifiedPurchase:
    """Fetch and verify one transaction. Looks in production, then sandbox."""
    for env_name in ["production", "sandbox"]:
        response = _api(env_name, "get_transaction_info", transaction_id)
        if response is None:
            continue
        if env_name == "sandbox" and not settings.IAP_ALLOW_SANDBOX:
            raise VerificationFailed("sandbox_not_allowed", "Sandbox purchases are not accepted here")
        purchase = decode_transaction(env_name, response.signedTransactionInfo)
        if purchase.transaction_id != str(transaction_id):
            raise VerificationFailed("transaction_mismatch", "Apple returned another transaction")
        return purchase
    raise VerificationFailed("transaction_not_found", "Apple has no such transaction")


def subscription_state(original_transaction_id: str, env_name: str) -> SubscriptionState:
    """Current state of one subscription from Apple's subscription status API."""
    response = _api(env_name, "get_all_subscription_statuses", original_transaction_id)
    if response is None:
        raise VerificationFailed("subscription_not_found", "Apple has no such subscription")

    for group in response.data or []:
        for item in group.lastTransactions or []:
            if str(item.originalTransactionId) != str(original_transaction_id):
                continue
            tx = _verify(env_name, "verify_and_decode_signed_transaction", item.signedTransactionInfo)
            renewal = None
            if item.signedRenewalInfo:
                renewal = _verify(env_name, "verify_and_decode_renewal_info", item.signedRenewalInfo)
            status = int(getattr(item, "rawStatus", None) or 0)
            expires_at = _ms(tx.expiresDate)
            grace_end = _ms(getattr(renewal, "gracePeriodExpiresDate", None)) if renewal else None
            if status == GRACE_PERIOD and grace_end and (not expires_at or grace_end > expires_at):
                expires_at = grace_end
            purchase = _to_purchase(tx)
            return SubscriptionState(
                store="apple",
                product_id=purchase.product_id,
                original_transaction_id=purchase.original_transaction_id,
                latest_transaction_id=purchase.transaction_id,
                environment=env_name,
                active=status in (ACTIVE, GRACE_PERIOD),
                expires_at=expires_at,
                auto_renew=bool(renewal and int(getattr(renewal, "rawAutoRenewStatus", 0) or 0) == 1),
                billing_issue=status in (BILLING_RETRY, GRACE_PERIOD),
                revoked=status == REVOKED or purchase.refunded_at is not None,
                account_token=purchase.account_token,
                purchased_at=purchase.purchased_at,
                price_amount=purchase.price_amount,
                currency=purchase.currency,
            )
    raise VerificationFailed("subscription_not_found", "Subscription missing from Apple's status")


# ---------------------------------------------------------------- notifications


def peek_environment(signed_payload: str) -> str:
    """Read the claimed environment before verifying, to pick the verifier.

    The verifier then checks the signature and that the environment matches,
    so a forged claim fails verification.
    """
    try:
        body = signed_payload.split(".")[1]
        body += "=" * (-len(body) % 4)
        claims = json.loads(base64.urlsafe_b64decode(body))
    except (IndexError, ValueError) as exc:
        raise VerificationFailed("malformed", "Not a signed payload") from exc
    return _env_name((claims.get("data") or claims.get("summary") or {}).get("environment"))


def decode_notification(signed_payload: str):
    """Verify an App Store Server Notification V2. Returns (env, decoded payload)."""
    env_name = peek_environment(signed_payload)
    if env_name == "sandbox" and not settings.IAP_ALLOW_SANDBOX:
        raise VerificationFailed("sandbox_not_allowed", "Sandbox notifications are not accepted here")
    return env_name, _verify(env_name, "verify_and_decode_notification", signed_payload)
