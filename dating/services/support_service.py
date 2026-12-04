"""Support chat between a bondmaker and Team Bondah.

One thread per bondmaker. The app only ever sees the shared "Team Bondah"
account; which admin answered is kept in SupportReply. Writing reopens a
resolved thread, and a thread waits until someone answers or resolves it.
"""

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from dating.models import Chat, Message, SupportReply, SupportThread

from . import chat_service

User = get_user_model()

TEAM_EMAIL = "team-bondah@system.bondah.org"
TEAM_NAME = "Team Bondah"


def team_user():
    """The account Team Bondah writes from. Inactive and without a password, so nobody signs in as it."""
    user, _ = User.objects.get_or_create(
        email=TEAM_EMAIL, defaults={"name": TEAM_NAME, "is_active": False, "password": "!"}
    )
    return user


def open_thread(user) -> SupportThread:
    """The user's thread, created on first use."""
    thread = SupportThread.objects.filter(user=user).first()
    if thread:
        return thread
    team = team_user()
    try:
        with transaction.atomic():
            chat = Chat.objects.create(chat_type="support", created_by=user)
            chat.participants.add(user, team)
            thread = SupportThread.objects.create(user=user, chat=chat)
            chat_service.ensure_participants(chat)
            return thread
    except IntegrityError:
        # Two taps raced; the other one's thread wins and this chat is rolled back
        return SupportThread.objects.get(user=user)


def user_wrote(chat, message) -> None:
    with transaction.atomic():
        thread = SupportThread.objects.select_for_update().filter(chat=chat).first()
        if thread is None:
            return
        thread.status = "open"
        thread.waiting_since = thread.waiting_since or message.timestamp
        thread.save(update_fields=["status", "waiting_since"])


def reply(thread, *, admin, content, last_seen_seq=None, client_message_id=None):
    """Returns (message, created). `last_seen_seq` is the newest message the
    admin had on screen: anything the bondmaker wrote after it still waits."""
    team = team_user()
    with transaction.atomic():
        thread = SupportThread.objects.select_for_update().get(pk=thread.pk)
        message, created = chat_service.send_message(
            chat=thread.chat,
            sender=team,
            data={"message_type": "text", "content": content},
            client_message_id=client_message_id,
        )
        if not created:
            return message, False
        SupportReply.objects.create(message=message, admin=admin)
        unseen = None
        if last_seen_seq is not None:
            unseen = (
                Message.objects.filter(chat=thread.chat, sender_id=thread.user_id, seq__gt=last_seen_seq, is_deleted=False)
                .order_by("seq")
                .values_list("timestamp", flat=True)
                .first()
            )
        thread.waiting_since = unseen
        thread.status = "open"
        thread.save(update_fields=["waiting_since", "status"])
    return message, True


def set_status(thread, status):
    thread.status = status
    fields = ["status"]
    if status == "resolved":
        thread.waiting_since = None
        fields.append("waiting_since")
    thread.save(update_fields=fields)
    return thread
