"""A bondmaker's daily tasks, streak and month tracker.

Tasks complete themselves: progress is counted from what the bondmaker really
did today (profiles opened, suggestions sent, ...), never from a "done" button.
The one exception is the invite, where sharing happens outside Bondah and all
we know is that the share sheet was used.

A completed task is stored as a BondmakerTaskCompletion, at most one per task
and day, and stays completed even if the post or message is deleted later.
Days are UTC days, like everywhere else in the bondmaker analytics.
"""

import logging
from datetime import datetime, time, timedelta, timezone as dt_timezone

from django.db import transaction
from django.utils import timezone

from dating.models import BondmakerTaskCompletion, Message, Post, SuggestedMatch, UserProfileView

from .analytics import clear_bondmaker_analytics_cache

logger = logging.getLogger(__name__)

REVIEW_PROFILES = "review_profiles"
SEND_SUGGESTIONS = "send_suggestions"
FOLLOW_UP = "follow_up"
POST_STORY = "post_story"
INVITE = "invite"

# In the order the app shows them
TARGETS = {
    REVIEW_PROFILES: 5,
    SEND_SUGGESTIONS: 5,
    FOLLOW_UP: 1,
    POST_STORY: 1,
    INVITE: 1,
}

# Written by the server, not by the bondmaker
_AUTOMATIC_MESSAGES = ("system", "matchmaker_intro", "call_start", "call_end")


def _today():
    return timezone.now().astimezone(dt_timezone.utc).date()


def _progress(task, user, day) -> int:
    start = datetime.combine(day, time.min, tzinfo=dt_timezone.utc)
    end = start + timedelta(days=1)
    if task == REVIEW_PROFILES:
        # One row per viewer and profile, so only profiles new to them count
        rows = UserProfileView.objects.filter(
            viewer=user, viewed_at__gte=start, viewed_at__lt=end, viewed_user__is_matchmaker=False
        )
    elif task == SEND_SUGGESTIONS:
        rows = SuggestedMatch.objects.filter(bondmaker=user, created_at__gte=start, created_at__lt=end)
    elif task == FOLLOW_UP:
        # A match made today isn't a past match yet
        rows = Message.objects.filter(
            sender=user,
            timestamp__gte=start,
            timestamp__lt=end,
            chat__chat_type="matchmaker_intro",
            chat__created_at__lt=start,
        ).exclude(message_type__in=_AUTOMATIC_MESSAGES)
    elif task == POST_STORY:
        rows = Post.objects.filter(author=user, created_at__gte=start, created_at__lt=end)
    else:
        return 0  # invites are only recorded as completions
    return rows.order_by()[: TARGETS[task]].count()


def _complete(user, task, day):
    _, created = BondmakerTaskCompletion.objects.get_or_create(
        bondmaker=user, task_name=task, period_start=day
    )
    if created:
        transaction.on_commit(lambda: clear_bondmaker_analytics_cache(user.id))


def record(user, task) -> None:
    """Call after the bondmaker did something that may finish `task`.

    Never raises: a problem here must not undo the message, post or suggestion.
    """
    if not user.is_matchmaker:
        return
    try:
        with transaction.atomic():
            day = _today()
            done = BondmakerTaskCompletion.objects.filter(bondmaker=user, task_name=task, period_start=day)
            if done.exists():
                return
            if task == INVITE or _progress(task, user, day) >= TARGETS[task]:
                _complete(user, task, day)
    except Exception:
        logger.exception("Could not record daily task %s for user %s", task, user.pk)


def review_profile(user, seeker) -> None:
    UserProfileView.objects.get_or_create(viewer=user, viewed_user=seeker, defaults={"source": "discover"})
    record(user, REVIEW_PROFILES)


def streak(user, today=None) -> int:
    """Days in a row with at least one completed task. Today only adds to it:
    the streak isn't lost until today ends without one."""
    today = today or _today()
    days = (
        BondmakerTaskCompletion.objects.filter(bondmaker=user, period_start__lte=today)
        .order_by("-period_start")
        .values_list("period_start", flat=True)
        .distinct()
    )
    count, expected = 0, today
    for day in days.iterator(chunk_size=100):
        if count == 0 and day == today - timedelta(days=1):
            expected = day
        if day != expected:
            break
        count += 1
        expected = day - timedelta(days=1)
    return count


def overview(user) -> dict:
    today = _today()
    month = list(
        BondmakerTaskCompletion.objects.filter(
            bondmaker=user, period_start__gte=today.replace(day=1), period_start__lte=today
        ).values_list("period_start", "task_name")
    )
    done_today = {task for day, task in month if day == today}
    tasks = []
    for task, target in TARGETS.items():
        completed = task in done_today
        tasks.append(
            {
                "key": task,
                "target": target,
                "progress": target if completed else _progress(task, user, today),
                "completed": completed,
            }
        )
    return {
        "date": today,
        "streak": streak(user, today),
        "active_days": sorted({day.day for day, _ in month}),
        "tasks": tasks,
    }
