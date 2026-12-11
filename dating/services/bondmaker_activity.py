"""Bondmaker Activity Feed entries that are not pushed: someone asked for a
match through you, asked to be visible under you, or started following you.

The app writes the sentence from `action` and `metadata`, so entries stay
in the bondmaker's language. Pushes for these events are sent elsewhere.
"""

from datetime import timedelta

from django.utils import timezone

from dating.models import Activity, MatchRequest

from .bondmaker_levels import COUNTED_STATUSES, MATCHES_PER_LEVEL, level_for

# A follow, unfollow, follow again inside this window is one entry.
FOLLOW_REPEAT_WINDOW = timedelta(hours=24)


def match_request(match_request, candidate) -> Activity:
    return Activity.objects.create(
        actor_id=match_request.requester_id,
        recipient_id=match_request.bondmaker_id,
        action="match_request",
        metadata={
            "match_request_id": match_request.id,
            "candidate_id": candidate.id,
            "candidate_name": candidate.name,
        },
    )


def visibility_request(visibility, *, is_renewal: bool) -> Activity:
    return Activity.objects.create(
        actor_id=visibility.owner_id,
        recipient_id=visibility.bondmaker_id,
        action="visibility_request",
        metadata={
            "visibility_id": visibility.id,
            "visibility": visibility.visibility,
            "is_renewal": is_renewal,
        },
    )


def new_follower(*, follower_id: int, bondmaker_id: int) -> Activity | None:
    recent = Activity.objects.filter(
        actor_id=follower_id,
        recipient_id=bondmaker_id,
        action="new_follower",
        created_at__gte=timezone.now() - FOLLOW_REPEAT_WINDOW,
    )
    if recent.exists():
        return None
    return Activity.objects.create(
        actor_id=follower_id, recipient_id=bondmaker_id, action="new_follower", metadata={}
    )


def level_unlocked_if_reached(bondmaker_id: int) -> Activity | None:
    """Call after a match is accepted: logs the level the bondmaker just reached."""
    total = MatchRequest.objects.filter(bondmaker_id=bondmaker_id, status__in=COUNTED_STATUSES).count()
    if total == 0 or total % MATCHES_PER_LEVEL:
        return None
    level = level_for(total)
    already = Activity.objects.filter(
        recipient_id=bondmaker_id, action="level_unlocked", metadata__level=level
    ).exists()
    if already:
        return None
    return Activity.objects.create(
        actor_id=bondmaker_id, recipient_id=bondmaker_id, action="level_unlocked", metadata={"level": level}
    )
