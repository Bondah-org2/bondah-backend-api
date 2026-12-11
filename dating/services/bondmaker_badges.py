"""Bondmaker badges: five tiers earned by reaching a level.

A badge is earned on reaching its level, counted the same way as the
dashboard (one level per MATCHES_PER_LEVEL accepted matches). Everyone starts
on level 1, so the first badge also needs one accepted match: a new bondmaker
has none yet.

The app holds the names, pictures and wording; the server only says which
badges are earned, when, and how many bondmakers own each.
"""

from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Count
from django.db.models.functions import Coalesce

from ..models import MatchRequest
from .bondmaker_levels import COUNTED_STATUSES, MATCHES_PER_LEVEL, level_for

User = get_user_model()

OWNED_BY_CACHE_KEY = "bondmaker_badges_owned_by"
OWNED_BY_CACHE_SECONDS = 3600


@dataclass(frozen=True)
class Badge:
    key: str
    level: int
    rarity: str

    @property
    def min_matches(self) -> int:
        return max(1, (self.level - 1) * MATCHES_PER_LEVEL)


# Lowest first. Keys and rarities are what the app translates.
BADGES = (
    Badge("connector", 1, "common"),
    Badge("professional", 10, "rare"),
    Badge("expert", 25, "epic"),
    Badge("senior", 45, "legendary"),
    Badge("principal", 70, "mythic"),
)


def top_badge_key(total_matches: int) -> str | None:
    """The highest badge these accepted matches have earned, if any."""
    earned = [b for b in BADGES if total_matches >= b.min_matches]
    return earned[-1].key if earned else None


def accepted_counts(bondmaker_ids) -> dict[int, int]:
    """{bondmaker id: counted matches}, in one grouped query."""
    ids = {i for i in bondmaker_ids if i}
    if not ids:
        return {}
    rows = (
        MatchRequest.objects.filter(bondmaker_id__in=ids, status__in=COUNTED_STATUSES)
        .values("bondmaker_id")
        .annotate(n=Count("id"))
    )
    return {row["bondmaker_id"]: row["n"] for row in rows}


def badge_keys_for(bondmaker_ids) -> dict[int, str | None]:
    """{bondmaker id: highest badge key or None} for a page of bondmakers."""
    counts = accepted_counts(bondmaker_ids)
    return {i: top_badge_key(counts.get(i, 0)) for i in bondmaker_ids}


def owned_by_percents() -> dict[str, float]:
    """{badge key: share of bondmakers who own it, in percent}. Cached an hour."""
    cached = cache.get(OWNED_BY_CACHE_KEY)
    if cached is not None:
        return cached

    total = User.objects.filter(is_matchmaker=True, is_active=True).count()
    counts = list(
        MatchRequest.objects.filter(status__in=COUNTED_STATUSES, bondmaker__is_matchmaker=True, bondmaker__is_active=True)
        .values("bondmaker_id")
        .annotate(n=Count("id"))
        .values_list("n", flat=True)
    )
    result = {}
    for badge in BADGES:
        owners = sum(1 for n in counts if n >= badge.min_matches)
        result[badge.key] = round(owners * 100 / total, 1) if total else 0.0
    cache.set(OWNED_BY_CACHE_KEY, result, OWNED_BY_CACHE_SECONDS)
    return result


def showroom(bondmaker) -> dict:
    """Every badge for this bondmaker: earned or not, when, and how rare."""
    accepted = MatchRequest.objects.filter(bondmaker=bondmaker, status__in=COUNTED_STATUSES)
    total = accepted.count()
    owned_by = owned_by_percents()

    # The match that earned each badge is the min_matches-th accepted one.
    ordered = accepted.annotate(when=Coalesce("decided_at", "created_at")).order_by("when", "id")
    badges = []
    for badge in BADGES:
        earned = total >= badge.min_matches
        earned_at = None
        if earned:
            earned_at = ordered.values_list("when", flat=True)[badge.min_matches - 1]
        badges.append(
            {
                "key": badge.key,
                "level": badge.level,
                "rarity": badge.rarity,
                "min_matches": badge.min_matches,
                "earned": earned,
                "earned_at": earned_at,
                "owned_by_percent": owned_by.get(badge.key, 0.0),
            }
        )
    return {
        "full_name": bondmaker.name or "",
        "level": level_for(total),
        "total_matches": total,
        "badges": badges,
    }
