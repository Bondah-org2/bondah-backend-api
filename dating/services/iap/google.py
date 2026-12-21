"""Google Play Developer API: verify, consume and acknowledge purchases.

Every call names our package, so a token from another app (or for another
product) is rejected by Google itself. Results are read from Google, never
from what the app reports.
"""

import functools
import json
import logging
from datetime import datetime, timezone as dt_timezone

from django.conf import settings

from .types import StoreUnavailable, SubscriptionState, VerificationFailed, VerifiedPurchase

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/androidpublisher"]

# ProductPurchase.purchaseState
PURCHASED, CANCELLED, PENDING = 0, 1, 2
# ProductPurchase.purchaseType (absent for a real purchase)
TEST_PURCHASE = 0

ACTIVE_STATES = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD"}
# Cancelled = auto-renew off; access continues until expiryTime.
STILL_PAID_STATES = ACTIVE_STATES | {"SUBSCRIPTION_STATE_CANCELED"}
BILLING_ISSUE_STATES = {"SUBSCRIPTION_STATE_IN_GRACE_PERIOD", "SUBSCRIPTION_STATE_ON_HOLD"}
PENDING_STATES = {"SUBSCRIPTION_STATE_PENDING"}


def is_configured() -> bool:
    return bool(settings.GOOGLE_PLAY_SERVICE_ACCOUNT_JSON or settings.GOOGLE_PLAY_SERVICE_ACCOUNT_PATH)


@functools.lru_cache(maxsize=1)
def _credentials():
    from google.oauth2 import service_account

    if settings.GOOGLE_PLAY_SERVICE_ACCOUNT_JSON:
        info = json.loads(settings.GOOGLE_PLAY_SERVICE_ACCOUNT_JSON)
    else:
        with open(settings.GOOGLE_PLAY_SERVICE_ACCOUNT_PATH, encoding="utf-8") as fh:
            info = json.load(fh)
    return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)


def _purchases():
    """The androidpublisher `purchases` resource. Raises StoreUnavailable if unset."""
    if not is_configured():
        raise StoreUnavailable("Google Play service account is not configured")
    from googleapiclient.discovery import build

    service = build("androidpublisher", "v3", credentials=_credentials(), cache_discovery=False)
    return service.purchases()


def _execute(request, *, not_found_code: str):
    """Run an API request, mapping failures to final vs. retryable errors."""
    from googleapiclient.errors import HttpError

    try:
        return request.execute(num_retries=2)
    except HttpError as exc:
        status = getattr(exc.resp, "status", 0)
        if status in (400, 404, 410):
            raise VerificationFailed(not_found_code, f"Google Play answered {status}") from exc
        logger.warning("Google Play API error %s", status)
        raise StoreUnavailable(f"Google Play answered {status}") from exc
    except (OSError, TimeoutError) as exc:
        raise StoreUnavailable(f"Google Play unreachable: {exc}") from exc


def _ms(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromtimestamp(int(value) / 1000, tz=dt_timezone.utc)


def _rfc3339(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _package() -> str:
    return settings.GOOGLE_PLAY_PACKAGE_NAME


# ---------------------------------------------------------------- one-time products


def verify_product(product_id: str, purchase_token: str) -> VerifiedPurchase:
    data = _execute(
        _purchases().products().get(
            packageName=_package(), productId=product_id, token=purchase_token
        ),
        not_found_code="purchase_not_found",
    )
    return product_from_api(product_id, purchase_token, data)


def product_from_api(product_id: str, purchase_token: str, data: dict) -> VerifiedPurchase:
    state = {PURCHASED: "purchased", CANCELLED: "cancelled", PENDING: "pending"}.get(
        int(data.get("purchaseState", -1)), "unknown"
    )
    if state == "unknown":
        raise VerificationFailed("unknown_state", f"purchaseState {data.get('purchaseState')!r}")
    return VerifiedPurchase(
        store="google",
        product_id=product_id,
        transaction_id=str(data.get("orderId") or ""),
        original_transaction_id=str(data.get("orderId") or ""),
        environment="sandbox" if data.get("purchaseType") == TEST_PURCHASE else "production",
        state=state,
        purchased_at=_ms(data.get("purchaseTimeMillis")),
        quantity=max(1, int(data.get("quantity") or 1)),
        account_token=data.get("obfuscatedExternalAccountId") or None,
        purchase_token=purchase_token,
        needs_consume=int(data.get("consumptionState", 0)) == 0,
        raw=data,
    )


def consume_product(product_id: str, purchase_token: str) -> None:
    """Consume so the coins can be bought again and Google never auto-refunds."""
    _execute(
        _purchases().products().consume(
            packageName=_package(), productId=product_id, token=purchase_token
        ),
        not_found_code="purchase_not_found",
    )


# ---------------------------------------------------------------- subscriptions


def verify_subscription(purchase_token: str) -> SubscriptionState:
    data = _execute(
        _purchases().subscriptionsv2().get(packageName=_package(), token=purchase_token),
        not_found_code="subscription_not_found",
    )
    return subscription_from_api(purchase_token, data)


def subscription_from_api(purchase_token: str, data: dict) -> SubscriptionState:
    line_items = data.get("lineItems") or []
    if not line_items:
        raise VerificationFailed("no_line_items", "Subscription has no line items")
    # One product per subscription purchase in this app; take the latest expiry.
    item = max(line_items, key=lambda li: li.get("expiryTime") or "")
    state = data.get("subscriptionState", "")
    expires_at = _rfc3339(item.get("expiryTime"))
    now = datetime.now(dt_timezone.utc)
    active = state in STILL_PAID_STATES and bool(expires_at and expires_at > now)
    order_id = item.get("latestSuccessfulOrderId") or data.get("latestOrderId") or ""
    return SubscriptionState(
        store="google",
        product_id=item.get("productId", ""),
        original_transaction_id=purchase_token,
        latest_transaction_id=str(order_id),
        environment="sandbox" if "testPurchase" in data else "production",
        active=active,
        expires_at=expires_at,
        auto_renew=bool((item.get("autoRenewingPlan") or {}).get("autoRenewEnabled")),
        billing_issue=state in BILLING_ISSUE_STATES,
        revoked=False,
        account_token=(data.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId"),
        replaces_original_transaction_id=data.get("linkedPurchaseToken") or "",
        purchased_at=_rfc3339(data.get("startTime")),
        needs_acknowledge=data.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_PENDING",
        pending=state in PENDING_STATES,
        raw=data,
    )


def acknowledge_subscription(product_id: str, purchase_token: str) -> None:
    _execute(
        _purchases().subscriptions().acknowledge(
            packageName=_package(), subscriptionId=product_id, token=purchase_token, body={}
        ),
        not_found_code="subscription_not_found",
    )


# ---------------------------------------------------------------- refunds


def list_voided(start_ms: int) -> list[dict]:
    """Voided (refunded, charged back, revoked) purchases since start_ms, all pages."""
    resource = _purchases().voidedpurchases()
    results, page_token = [], None
    while True:
        params = dict(packageName=_package(), startTime=str(start_ms), type=1, maxResults=1000)
        if page_token:
            params["token"] = page_token
        data = _execute(resource.list(**params), not_found_code="voided_list_failed")
        results.extend(data.get("voidedPurchases") or [])
        page_token = (data.get("tokenPagination") or {}).get("nextPageToken")
        if not page_token:
            return results
