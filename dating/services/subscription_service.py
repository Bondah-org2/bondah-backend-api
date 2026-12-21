"""Subscriptions: what a user's plan unlocks, the free daily swipe limit,
and saving the subscription state the App Store / Google Play report.

Tiers (rebuild decisions):
- free:  10 swipes a day (likes and passes), own country only.
- pro:   unlimited swipes, undo.
- prime: everything in Pro, plus read receipts and a worldwide swipe deck.
Bondmakers always see read receipts.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from ..models import DailySwipeCount, SubscriptionPlan, UserSubscription

FREE_DAILY_SWIPES = 10
TIER_RANK = {"free": 0, "pro": 1, "prime": 2}
ENTITLEMENT_CACHE_SECONDS = 60


@dataclass(frozen=True)
class Entitlements:
    tier: str
    unlimited_swipes: bool
    undo: bool
    read_receipts: bool
    global_access: bool
    daily_swipe_limit: int | None
    plan_id: int | None = None
    plan_name: str | None = None
    duration: str | None = None
    expires_at: str | None = None
    auto_renew: bool = False
    store: str | None = None
    billing_issue: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _cache_key(user_id: int) -> str:
    return f"entitlements:v1:{user_id}"


def invalidate(user_id: int) -> None:
    cache.delete(_cache_key(user_id))


def current_subscription(user) -> UserSubscription | None:
    """The user's best active subscription (highest tier, then latest end)."""
    subs = (
        UserSubscription.objects.filter(user=user, status="active", end_date__gt=timezone.now())
        .select_related("plan")
    )
    return max(
        subs,
        key=lambda s: (TIER_RANK.get(s.plan.name, 0), s.end_date),
        default=None,
    )


def entitlements_for(user) -> Entitlements:
    cached = cache.get(_cache_key(user.id))
    if cached is not None:
        return cached

    sub = current_subscription(user)
    plan = sub.plan if sub else None
    tier = plan.name if plan else "free"
    unlimited = bool(plan and plan.unlimited_swipes)
    result = Entitlements(
        tier=tier,
        unlimited_swipes=unlimited,
        undo=bool(plan and plan.undo_swipes),
        read_receipts=bool(plan and plan.read_receipt) or bool(user.is_matchmaker),
        global_access=bool(plan and plan.global_access),
        daily_swipe_limit=None if unlimited else FREE_DAILY_SWIPES,
        plan_id=plan.id if plan else None,
        plan_name=plan.display_name if plan else None,
        duration=plan.duration if plan else None,
        expires_at=sub.end_date.isoformat() if sub else None,
        auto_renew=bool(sub and sub.auto_renew),
        store=(sub.store or None) if sub else None,
        billing_issue=bool(sub and sub.billing_issue_at),
    )

    # Never cache past the moment the subscription runs out.
    ttl = ENTITLEMENT_CACHE_SECONDS
    if sub:
        seconds_left = int((sub.end_date - timezone.now()).total_seconds())
        ttl = max(1, min(ttl, seconds_left))
    cache.set(_cache_key(user.id), result, ttl)
    return result


# ---------------------------------------------------------------- daily swipes


class SwipeLimitReached(Exception):
    def __init__(self, resets_at: datetime):
        super().__init__("Daily swipe limit reached.")
        self.resets_at = resets_at


def user_zone(tz_name: str | None):
    """The user's timezone from the app's X-Timezone header (IANA name), else UTC."""
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return dt_timezone.utc


def _local_day(tz) -> tuple:
    now_local = timezone.now().astimezone(tz)
    day = now_local.date()
    resets_at = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return day, resets_at


def swipe_quota(user, tz_name: str | None = None) -> dict:
    ent = entitlements_for(user)
    day, resets_at = _local_day(user_zone(tz_name))
    used = (
        DailySwipeCount.objects.filter(user=user, day=day).values_list("count", flat=True).first()
        or 0
    )
    limit = ent.daily_swipe_limit
    return {
        "unlimited": limit is None,
        "limit": limit,
        "used": used,
        "remaining": None if limit is None else max(0, limit - used),
        "resets_at": resets_at.isoformat(),
    }


def consume_swipe(user, tz_name: str | None = None) -> None:
    """Count one swipe. Raises SwipeLimitReached for free users over the limit.

    Call inside the transaction that records the swipe, so a failed swipe
    doesn't use up the allowance.
    """
    ent = entitlements_for(user)
    day, resets_at = _local_day(user_zone(tz_name))

    if ent.daily_swipe_limit is None:
        # Still counted, for analytics; no limit applied.
        updated = DailySwipeCount.objects.filter(user=user, day=day).update(count=F("count") + 1)
    else:
        updated = DailySwipeCount.objects.filter(
            user=user, day=day, count__lt=ent.daily_swipe_limit
        ).update(count=F("count") + 1)
        if not updated and DailySwipeCount.objects.filter(user=user, day=day).exists():
            raise SwipeLimitReached(resets_at)

    if not updated:
        try:
            with transaction.atomic():
                DailySwipeCount.objects.create(user=user, day=day, count=1)
        except IntegrityError:
            # Another swipe created today's row first; count against it.
            consume_swipe(user, tz_name)


# ---------------------------------------------------------------- store state


def plan_for_product(store: str, product_id: str) -> SubscriptionPlan | None:
    if not product_id:
        return None
    field = "apple_product_id" if store == "apple" else "google_product_id"
    return SubscriptionPlan.objects.filter(**{field: product_id}).first()


def apply_store_state(user, plan: SubscriptionPlan, state) -> UserSubscription | None:
    """Save a subscription's current state, as just read from the store.

    `state` is an iap.types.SubscriptionState. Every call carries the whole
    current state (never a delta), so repeated or out-of-order notifications
    can't leave the row wrong: the last read wins and it is always fresh.
    Returns the row, or None when there is nothing to record (an inactive
    subscription we have never seen).
    """
    now = timezone.now()
    with transaction.atomic():
        sub = (
            UserSubscription.objects.select_for_update()
            .filter(store=state.store, original_transaction_id=state.original_transaction_id)
            .first()
        )
        if sub is None:
            if not state.active:
                return None
            sub = UserSubscription(
                user=user,
                store=state.store,
                original_transaction_id=state.original_transaction_id,
                payment_method=state.store,
                end_date=state.expires_at or now,
            )

        sub.plan = plan
        sub.transaction_id = state.latest_transaction_id or sub.transaction_id
        sub.auto_renew = state.auto_renew and state.active
        if state.revoked:
            sub.status = "cancelled"
            sub.end_date = min(sub.end_date, now) if sub.pk else now
            sub.auto_renew = False
        elif state.active:
            sub.status = "active"
            sub.end_date = state.expires_at or sub.end_date
        else:
            sub.status = "expired"
            sub.end_date = min(state.expires_at or now, now)
        if state.billing_issue:
            sub.billing_issue_at = sub.billing_issue_at or now
        else:
            sub.billing_issue_at = None
        sub.save()

        # Google upgrade / downgrade: the new purchase replaces the old token.
        if state.replaces_original_transaction_id:
            replaced = UserSubscription.objects.filter(
                store=state.store, original_transaction_id=state.replaces_original_transaction_id
            ).exclude(pk=sub.pk)
            affected = list(replaced.values_list("user_id", flat=True))
            replaced.update(status="expired", end_date=now, auto_renew=False)
            for uid in affected:
                transaction.on_commit(lambda uid=uid: invalidate(uid))

        transaction.on_commit(lambda: invalidate(sub.user_id))
    return sub
