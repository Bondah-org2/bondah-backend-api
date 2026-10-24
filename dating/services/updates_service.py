"""Updates: the entries on a person's Updates screen, each pushed to their phone.

- Bond Story: someone liked your post, commented on it or liked your comment.
- Suggestion: your bondmaker suggested someone for you.
- Visibility: your visibility with a bondmaker ends in a few days, or has ended.

An entry is an Activity row (the Updates list reads them back), saved first
and pushed once the transaction commits. Tapping the push or the in-app banner
opens where the person acts on it: Updates, Suggestions or their visibility.
"""

from django.db import transaction

from dating.models import Activity

# What the app groups an entry under (the push "kind"), by Activity action.
KINDS = {
    "post_like": "bondstory",
    "post_comment": "bondstory",
    "comment_like": "bondstory",
    "match_suggestion": "suggestion",
    "visibility_ending": "visibility",
    "visibility_ended": "visibility",
}

PUSH_TITLES = {
    "bondstory": "Bond Story",
    "match_suggestion": "New match suggestion",
    "visibility_ending": "Your visibility ends soon",
    "visibility_ended": "Your visibility has ended",
}


def kind_of(action: str) -> str:
    return KINDS[action]


def push_title(action: str) -> str:
    return PUSH_TITLES.get(action) or PUSH_TITLES[kind_of(action)]


def record(*, actor_id, recipient_id, action: str, metadata: dict) -> Activity:
    """Save an Updates entry and push it after commit."""
    if action not in KINDS:
        raise ValueError(f"{action} is not an Updates entry")
    activity = Activity.objects.create(
        actor_id=actor_id, recipient_id=recipient_id, action=action, metadata=metadata
    )

    from dating.tasks import push_update

    transaction.on_commit(lambda: push_update.delay(str(activity.id)))
    return activity
