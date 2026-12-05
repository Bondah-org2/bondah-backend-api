"""Learns what each love seeker is drawn to and turns it into suggestions.

Signals
    Every love tap is recorded as love, whether or not the match request went
    out (no coins, daily limit, person no longer visible, undone later). A pass
    is recorded as pass. One row per seeker and profile; love wins over a
    later pass. Undoing a pass forgets it (it was a slip of the finger).

Learning (per seeker, rebuilt from their last MAX_SIGNALS signals)
    Each profile is described by discrete features (goal, age band, religion,
    each trait, each hobby, habits, ...). Recent signals count more (half-life
    HALF_LIFE_DAYS). For every feature the engine learns
    - contrast: how much more often the seeker loves than passes profiles with
      it, as a smoothed log-odds lift over their overall love rate;
    - affinity: how often it shows up among the people they love, so a seeker
      who only ever loves still teaches the engine something.
    The weights and a confidence (grows with the number of signals) are stored
    in TasteProfile.

Scoring a candidate (used by recommendation_service for Explore more profile)
    - taste fit: the seeker's weights over the candidate's features;
    - loved by similar seekers: people who loved the same profiles as the seeker
      also loved this candidate (collaborative filtering);
    - mutual: the candidate's own learned taste likes the seeker back.
"""

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Max
from django.utils import timezone

from dating.models import LoveSignal, TasteProfile

logger = logging.getLogger(__name__)

MAX_SIGNALS = 400
SIGNAL_WINDOW_DAYS = 180
HALF_LIFE_DAYS = 60
SMOOTHING = 3.0  # pseudo-signals pulling a feature's love rate to the seeker's own rate
AFFINITY_WEIGHT = 1.5
MAX_WEIGHT = 3.0
KEEP_WEIGHTS = 200
CONFIDENT_AT = 20  # signals needed for full trust in the learned weights
LIST_FAMILY_CAP = 2.0  # traits / hobbies can't swamp the rest however many there are
REBUILD_DELAY_SECONDS = 30

# Points added to the stated-preference score (which tops out around 100).
TASTE_POINTS = 30
SIMILAR_POINTS = 15
MUTUAL_POINTS = 10
PEER_LOVES = 200  # my recent loves used to find similar seekers
PEERS = 100
PEER_WINDOW_DAYS = 120

_SCALAR_FIELDS = (
    ("gender", "gender"),
    ("goal", "dating_type"),
    ("religion", "religion"),
    ("edu", "education_level"),
    ("ethnicity", "ethnicity"),
    ("smoke", "smoking_preference"),
    ("drink", "drinking_preference"),
    ("havekids", "have_kids"),
    ("wantkids", "want_kids"),
    ("pet", "pet_preference"),
    ("exercise", "exercise_frequency"),
    ("personality", "personality_type"),
    ("lovelang", "love_language"),
    ("city", "city"),
)
_LIST_FIELDS = (("trait", ("traits",)), ("hobby", ("hobbies", "interests")))
LIST_FAMILIES = {family for family, _ in _LIST_FIELDS}
MAX_LIST_ITEMS = 12

# Fields features() reads; .only() these when loading many profiles.
FEATURE_FIELDS = tuple(
    {f for _, f in _SCALAR_FIELDS}
    | {f for _, fields in _LIST_FIELDS for f in fields}
    | {"date_of_birth", "bio", "profile_picture"}
)


def _clean(value) -> str:
    return str(value).strip().lower()[:40] if value is not None else ""


def features(user) -> list[str]:
    """The profile as a list of feature keys, such as "goal:marriage"."""
    keys = []
    for family, field in _SCALAR_FIELDS:
        value = _clean(getattr(user, field, None))
        if value:
            keys.append(f"{family}:{value}")
    for family, fields in _LIST_FIELDS:
        seen = set()
        for field in fields:
            for item in getattr(user, field, None) or []:
                value = _clean(item)
                if value and value not in seen and len(seen) < MAX_LIST_ITEMS:
                    seen.add(value)
                    keys.append(f"{family}:{value}")
    age = getattr(user, "age", None) if getattr(user, "date_of_birth", None) else None
    if age:
        low = (age // 5) * 5
        keys.append(f"age:{low}-{low + 4}")
    if getattr(user, "bio", ""):
        keys.append("has:bio")
    if getattr(user, "profile_picture", None):
        keys.append("has:photo")
    return keys


# --------------------------------------------------------------------------
# Signals
# --------------------------------------------------------------------------

def record(seeker, target, kind: str, outcome: str) -> None:
    """Remember a love or pass tap. Never raises: a swipe must not fail because
    of the learning side."""
    if kind not in ("love", "pass") or seeker.pk == target.pk:
        return
    if seeker.is_matchmaker or target.is_matchmaker:
        return
    try:
        _record(seeker, target, kind, outcome)
    except Exception:  # noqa: BLE001 - learning is best effort
        logger.exception("Could not record a love signal %s -> %s", seeker.pk, target.pk)
        return
    schedule_rebuild(seeker.pk)


def _record(seeker, target, kind, outcome):
    snapshot = features(target)
    with transaction.atomic():
        signal = (
            LoveSignal.objects.select_for_update()
            .filter(seeker=seeker, target=target)
            .first()
        )
        if signal is None:
            try:
                with transaction.atomic():
                    LoveSignal.objects.create(
                        seeker=seeker, target=target, kind=kind, outcome=outcome, features=snapshot
                    )
                return
            except IntegrityError:  # a parallel tap created it first
                signal = LoveSignal.objects.select_for_update().get(seeker=seeker, target=target)
        if signal.kind == "love" and kind == "pass":
            return  # a love tap stays love
        signal.kind = kind
        signal.outcome = outcome
        signal.features = snapshot
        signal.taps = min(signal.taps + 1, 32767)
        signal.save(update_fields=["kind", "outcome", "features", "taps", "updated_at"])


def undo(seeker, target_id: int, undone_type: str) -> None:
    """A pass that was undone is forgotten; an undone love still counts as love."""
    if undone_type in ("pass", "dislike"):
        LoveSignal.objects.filter(seeker=seeker, target_id=target_id, kind="pass").delete()
    else:
        LoveSignal.objects.filter(seeker=seeker, target_id=target_id, kind="love").update(
            outcome="undone", updated_at=timezone.now()
        )
    schedule_rebuild(seeker.pk)


def schedule_rebuild(user_id: int) -> None:
    """Rebuild the taste profile once, shortly after a burst of swipes."""
    if not cache.add(f"taste:rebuild:{user_id}", 1, REBUILD_DELAY_SECONDS):
        return

    def enqueue():
        from dating.tasks import rebuild_taste_profile

        try:
            rebuild_taste_profile.apply_async((user_id,), countdown=REBUILD_DELAY_SECONDS)
        except Exception:  # noqa: BLE001 - recommend() rebuilds lazily if this is lost
            logger.warning("Could not queue a taste rebuild for %s", user_id, exc_info=True)
            cache.delete(f"taste:rebuild:{user_id}")

    transaction.on_commit(enqueue)


# --------------------------------------------------------------------------
# Learning
# --------------------------------------------------------------------------

def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def learn(signals, now=None) -> tuple[dict, float, float, int, int]:
    """(weights, confidence, total love weight, loves, passes) from
    (kind, features, updated_at) rows."""
    now = now or timezone.now()
    pos = defaultdict(float)
    neg = defaultdict(float)
    love_w = pass_w = 0.0
    loves = passes = 0
    for kind, keys, when in signals:
        age_days = max(0.0, (now - when).total_seconds() / 86400)
        w = 0.5 ** (age_days / HALF_LIFE_DAYS)
        bucket = pos if kind == "love" else neg
        for key in set(keys or []):
            bucket[key] += w
        if kind == "love":
            love_w += w
            loves += 1
        else:
            pass_w += w
            passes += 1

    if loves == 0:
        return {}, 0.0, 0.0, loves, passes

    base_rate = (love_w + 1) / (love_w + pass_w + 2)
    base_logit = _logit(base_rate)
    weights = {}
    for key in set(pos) | set(neg):
        p, n = pos[key], neg[key]
        rate = (p + SMOOTHING * base_rate) / (p + n + SMOOTHING)
        contrast = _logit(rate) - base_logit
        affinity = AFFINITY_WEIGHT * p / (love_w + 2)
        weight = max(-MAX_WEIGHT, min(MAX_WEIGHT, contrast + affinity))
        if abs(weight) >= 0.05:
            weights[key] = round(weight, 3)
    if len(weights) > KEEP_WEIGHTS:
        weights = dict(sorted(weights.items(), key=lambda kv: -abs(kv[1]))[:KEEP_WEIGHTS])

    confidence = min(1.0, (loves + passes) / CONFIDENT_AT)
    return weights, confidence, love_w, loves, passes


def rebuild(user_id: int) -> TasteProfile:
    since = timezone.now() - timedelta(days=SIGNAL_WINDOW_DAYS)
    rows = list(
        LoveSignal.objects.filter(seeker_id=user_id, updated_at__gte=since)
        .order_by("-updated_at")
        .values_list("kind", "features", "updated_at")[:MAX_SIGNALS]
    )
    weights, confidence, _, loves, passes = learn(rows)
    profile, _ = TasteProfile.objects.update_or_create(
        user_id=user_id,
        defaults={"weights": weights, "confidence": confidence, "loves": loves, "passes": passes},
    )
    return profile


def taste_for(user) -> TasteProfile | None:
    """The seeker's taste, rebuilt here if it's missing or behind their signals
    (so suggestions stay right even when the worker is down)."""
    profile = TasteProfile.objects.filter(user=user).first()
    latest = LoveSignal.objects.filter(seeker=user).aggregate(at=Max("updated_at"))["at"]
    if latest is None:
        return profile
    if profile is None or profile.updated_at < latest:
        profile = rebuild(user.pk)
    return profile


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def raw_fit(weights: dict, keys) -> float:
    total = 0.0
    lists = defaultdict(float)
    for key in keys:
        w = weights.get(key)
        if not w:
            continue
        family = key.split(":", 1)[0]
        if family in LIST_FAMILIES:
            lists[family] += w
        else:
            total += w
    for value in lists.values():
        total += max(-LIST_FAMILY_CAP, min(LIST_FAMILY_CAP, value))
    return total


def fit_points(profile: TasteProfile | None, keys, max_points: int) -> int:
    if profile is None or not profile.weights or profile.confidence <= 0:
        return 0
    return round(max_points * math.tanh(raw_fit(profile.weights, keys) / 3) * profile.confidence)


def similar_seeker_points(seeker, candidate_ids) -> dict[int, int]:
    """Candidate id -> points for being loved by seekers who love what I love."""
    if not candidate_ids:
        return {}
    since = timezone.now() - timedelta(days=PEER_WINDOW_DAYS)
    my_loves = list(
        LoveSignal.objects.filter(seeker=seeker, kind="love")
        .order_by("-updated_at")
        .values_list("target_id", flat=True)[:PEER_LOVES]
    )
    if not my_loves:
        return {}
    peers = dict(
        LoveSignal.objects.filter(target_id__in=my_loves, kind="love", updated_at__gte=since)
        .exclude(seeker=seeker)
        .values("seeker_id")
        .annotate(overlap=Count("id"))
        .order_by("-overlap")
        .values_list("seeker_id", "overlap")[:PEERS]
    )
    if not peers:
        return {}

    votes = defaultdict(float)
    rows = (
        LoveSignal.objects.filter(
            seeker_id__in=list(peers), target_id__in=list(candidate_ids), kind="love",
            updated_at__gte=since,
        )
        .values_list("seeker_id", "target_id")
    )
    for peer_id, target_id in rows:
        votes[target_id] += math.sqrt(peers[peer_id])
    if not votes:
        return {}
    best = max(votes.values())
    return {tid: round(SIMILAR_POINTS * v / best) for tid, v in votes.items()}


def mutual_points(seeker, candidate_ids) -> dict[int, int]:
    """Candidate id -> points for the candidate's own taste liking the seeker."""
    if not candidate_ids:
        return {}
    my_keys = features(seeker)
    points = {}
    for profile in TasteProfile.objects.filter(user_id__in=list(candidate_ids), confidence__gt=0).only(
        "user_id", "weights", "confidence"
    ):
        value = fit_points(profile, my_keys, MUTUAL_POINTS)
        if value:
            points[profile.user_id] = value
    return points


@dataclass
class Insight:
    taste: int = 0
    similar: int = 0
    mutual: int = 0

    @property
    def total(self) -> int:
        return self.taste + self.similar + self.mutual

    @property
    def reasons(self) -> list[str]:
        out = []
        if self.taste >= 5:
            out.append("your_type")
        if self.similar >= 5:
            out.append("loved_by_similar")
        if self.mutual >= 3:
            out.append("likes_your_type")
        return out


def insights(seeker, candidates) -> dict[int, Insight]:
    """Behaviour-based points for each candidate, in three queries plus the
    taste lookup, whatever the pool size."""
    ids = [c.pk for c in candidates]
    taste = taste_for(seeker)
    similar = similar_seeker_points(seeker, ids)
    mutual = mutual_points(seeker, ids)
    result = {}
    for c in candidates:
        result[c.pk] = Insight(
            taste=fit_points(taste, features(c), TASTE_POINTS),
            similar=similar.get(c.pk, 0),
            mutual=mutual.get(c.pk, 0),
        )
    return result

