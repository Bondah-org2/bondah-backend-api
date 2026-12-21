import logging

from celery import shared_task
from pybreaker import CircuitBreakerError

logger = logging.getLogger(__name__)
from django.utils import timezone
from django.contrib.auth import get_user_model
from .models import Visibility, Notification, DeviceRegistration
from .integrations.brevo import send_email
from django.template.loader import render_to_string
from django.conf import settings
from django.core.management import call_command


@shared_task
def expire_visibilities():
    """End visibility periods that ran out (tells the seeker) and send the
    "ends in 3 days" reminders. Runs hourly."""
    from .services.visibility_services import end_finished_visibilities, remind_expiring_visibilities

    def drain(step, batch_size=500):
        total = 0
        while True:
            done = step(batch_size=batch_size)
            total += done
            if done < batch_size:
                return total

    ended = drain(end_finished_visibilities)
    reminded = drain(remind_expiring_visibilities)
    return f"{ended} visibilities ended, {reminded} reminders sent."


@shared_task
def notify_user(user_id, title, message, data=None):
    from .integrations.firebase import send_push_notification
    from .integrations.expo import send_push_notification as expo_send_push_notif

    User = get_user_model()
    user = User.objects.get(id=user_id)
    # 1. Save notification in DB
    notification = Notification.objects.create(
        user=user,
        title=title,
        message=message,
    )

    # The entry above is always kept; "push off" only silences the phone
    if not user.push_notifications_enabled:
        return notification.id

    # 2. Fetch active tokens for the user
    tokens = DeviceRegistration.objects.filter(
        user=user,
        is_active=True
    ).only("push_token", "token_type")

    # 3. Send push notification to each device
    for token in tokens:
        try:
            if token.token_type == "expo":
                expo_send_push_notif(
                    token=token.push_token,
                    title=title,
                    body=message,
                    data=data or {}
                )
            else:
                send_push_notification(
                    token=token.push_token,
                    title=title,
                    body=message,
                    data=data or {},
                )
        except CircuitBreakerError:
            logger.error("Firebase circuit breaker is open — push notification not sent to user %s", user_id)
            break
        except Exception as e:
            logger.error("Push notification failed for user %s: %s", user_id, e, exc_info=True)

    return notification.id

@shared_task
def push_update(activity_id):
    """Push an Updates entry (Bond Story, suggestion, visibility) to the
    recipient's devices.

    The Activity row is the entry itself (listed on Updates), so no
    Notification row is written. Skips people who turned push off, likes for
    people who turned like alerts off, and suggestions for people who turned
    match alerts off. Visibility notices always go (renewing keeps them seen).
    The data tells the app where a tap goes.
    """
    from .integrations.firebase import send_push_notification
    from .integrations.expo import send_push_notification as expo_send_push_notif
    from .models import Activity
    from .services import updates_service

    activity = (
        Activity.objects.select_related("actor", "recipient")
        .filter(pk=activity_id, action__in=Activity.UPDATE_ACTIONS)
        .first()
    )
    recipient = activity.recipient if activity else None
    if not recipient or not recipient.is_active or not recipient.push_notifications_enabled:
        return 0
    if activity.action in ("post_like", "comment_like") and not recipient.notify_on_like:
        return 0
    if activity.action == "match_suggestion" and not recipient.notify_on_new_match:
        return 0

    metadata = activity.metadata or {}
    title = updates_service.push_title(activity.action)
    body = activity.render_message()
    data = {
        "type": "activity",
        "kind": updates_service.kind_of(activity.action),
        "action": activity.action,
        "activity_id": str(activity.id),
        "post_id": metadata.get("post_id"),
        "suggestion_id": metadata.get("suggestion_id"),
        "visibility_id": metadata.get("visibility_id"),
        "actor_avatar": _activity_avatar(activity.actor),
    }

    sent = 0
    for device in DeviceRegistration.objects.filter(user=recipient, is_active=True).only("push_token", "token_type"):
        try:
            send = expo_send_push_notif if device.token_type == "expo" else send_push_notification
            if send(token=device.push_token, title=title, body=body, data=data):
                sent += 1
        except CircuitBreakerError:
            logger.error("Push circuit breaker is open, update not sent to user %s", recipient.id)
            break
        except Exception as e:
            logger.error("Update push failed for user %s: %s", recipient.id, e, exc_info=True)
    return sent


def _activity_avatar(actor):
    """The actor's photo as the app sees it in Updates (refs signed, like the API renderer does)."""
    from .services import media_storage

    ref = (actor.bondmaker_profile_picture if actor.is_matchmaker else None) or actor.profile_picture
    if not ref:
        return None
    return media_storage.sign_ref(ref) if media_storage.is_ref(ref) else ref


@shared_task
def send_otp_email(email, otp, user_name: str = "there", subject: str = "Verify your email"):
    html_body = render_to_string("emails/otp_verification.html", {"user_name": user_name, "otp_code": list(str(otp))})
    plain_text = (
        f"Hello {user_name}, \n\n"
        f"Your verification code is: {otp}\n\n"
        "If you didn't request this code, please ignore this email."
    )
    try:
        send_email(
            recipient_email=email,
            subject=subject,
            html_content=html_body,
            plain_text=plain_text,
        )
    except CircuitBreakerError:
        logger.error("Email circuit breaker is open — OTP email not sent to %s", email)
    except Exception as e:
        logger.error("Failed to send OTP email to %s: %s", email, e, exc_info=True)
        raise

@shared_task
def send_bondmaker_approval_email(name: str, email: str):
    html_body = render_to_string("emails/bondmaker_approval.html", {"bondmaker_name": name})
    plain_text = f"Hello {name}, \n\nYour BondMaker application has been accepted."
    try:
        send_email(
            recipient_email=email,
            subject="Your Bondmaker Application Has Been Approved 🎉",
            html_content=html_body,
            plain_text=plain_text,
        )
    except CircuitBreakerError:
        logger.error("Email circuit breaker is open — approval email not sent to %s", email)
    except Exception as e:
        logger.error("Failed to send approval email to %s: %s", email, e, exc_info=True)
        raise

@shared_task
def send_bondmaker_rejection_email(name: str, email: str, reason: str | None = "Portfolio did not meet current community standards."):
    html_body = render_to_string("emails/bondmaker_rejection.html", {"bondmaker_name": name, "reason": reason})
    plain_text = f"Hello {name}, \n\nYour BondMaker application has been rejected.\nReason: {reason or 'Not specified'}"
    try:
        send_email(
            recipient_email=email,
            subject="Your Bondmaker Application Has Been Rejected",
            html_content=html_body,
            plain_text=plain_text,
        )
    except CircuitBreakerError:
        logger.error("Email circuit breaker is open — rejection email not sent to %s", email)
    except Exception as e:
        logger.error("Failed to send rejection email to %s: %s", email, e, exc_info=True)
        raise


@shared_task
def send_password_reset_email(email, otp, user_name: str = "there", ip_address: str = "Unknown", user_agent: str = "Unknown device", reset_time: str = ""):
    html_body = render_to_string(
        "emails/password_reset.html",
        {
            "user_name": user_name,
            "otp_code": list(str(otp)),
            "ip_address": ip_address,
            "user_agent": user_agent,
            "reset_time": reset_time,
        }
    )
    plain_text = (
        f"Hello {user_name},\n\n"
        f"Your password reset OTP is: {otp}\n\n"
        f"Request details:\n"
        f"  Time: {reset_time}\n"
        f"  IP Address: {ip_address}\n"
        f"  Device: {user_agent}\n\n"
        "If you didn't request this, please secure your account immediately."
    )
    try:
        send_email(
            recipient_email=email,
            subject="Reset Your Bondah Password",
            html_content=html_body,
            plain_text=plain_text,
        )
    except CircuitBreakerError:
        logger.error("Email circuit breaker is open — password reset email not sent to %s", email)
    except Exception as e:
        logger.error("Failed to send password reset email to %s: %s", email, e, exc_info=True)
        raise

SECURITY_NOTICES = {
    "password_changed": (
        "Your Bondah password was changed",
        "Your password was just changed",
        "Your Bondah password was changed and every other device was signed out.",
    ),
    "password_reset": (
        "Your Bondah password was reset",
        "Your password was just reset",
        "Your Bondah password was reset with a code sent to this address, and every device was signed out.",
    ),
    "email_change_requested": (
        "Someone asked to change your Bondah email",
        "An email change was requested",
        "Someone signed in to your Bondah account asked to change its email to {other_email}. It only changes once the code sent to that address is entered.",
    ),
    "email_changed": (
        "Your Bondah email was changed",
        "Your email address was changed",
        "The email on your Bondah account was changed to {other_email}. This address will no longer sign in.",
    ),
}


@shared_task
def send_security_notice_email(email, kind, user_name: str = "there", other_email: str = ""):
    """Tells the account owner about a password or email change."""
    subject, heading, body = SECURITY_NOTICES[kind]
    body = body.format(other_email=other_email)
    footer = "If this wasn't you, reset your password from the Bondah sign-in screen straight away and contact support@bondah.org."
    html_body = render_to_string(
        "emails/security_notice.html",
        {"user_name": user_name, "heading": heading, "body": body, "footer": footer},
    )
    plain_text = f"Hello {user_name},\n\n{body}\n\n{footer}"
    try:
        send_email(recipient_email=email, subject=subject, html_content=html_body, plain_text=plain_text)
    except CircuitBreakerError:
        logger.error("Email circuit breaker is open, security notice not sent to %s", email)
    except Exception as e:
        logger.error("Failed to send security notice to %s: %s", email, e, exc_info=True)
        raise


@shared_task
def run_delete_underage_accounts():
    call_command("delete_underage_accounts")


@shared_task
def purge_deleted_accounts():
    """Wipe accounts whose 30-day deletion grace period is over."""
    from .services import account_service

    return account_service.purge_due_accounts()



CHAT_PUSH_PREVIEWS = {
    "image": "Sent a photo",
    "video": "Sent a video",
    "voice_note": "Sent a voice message",
}


def _chat_push_body(message):
    if message.message_type == "text":
        text = (message.content or "").strip()
        return text if len(text) <= 120 else f"{text[:117]}..."
    return CHAT_PUSH_PREVIEWS.get(message.message_type, "Sent a message")


@shared_task
def send_chat_message_push(message_id):
    """
    Push a new chat message to every other member's devices.

    Delivery itself never depends on this task: the message is already stored
    and every device catches up through sync. Skips members who muted the chat,
    turned push or message alerts off, or have this chat open right now. Unlike notify_user, no
    Notification rows are written, so chats don't flood the notification inbox.
    """
    from exponent_server_sdk import DeviceNotRegisteredError, PushServerError, PushTicketError
    from django.db.models import Q
    from requests.exceptions import ConnectionError as RequestsConnectionError, HTTPError

    from .integrations.expo import publish as publish_expo_push
    from .integrations.firebase import send_push_notification as send_fcm_push
    from .models import ChatParticipant, Message
    from .services import presence

    message = (
        Message.objects.select_related("sender", "chat")
        .filter(pk=message_id)
        .first()
    )
    if not message or message.is_deleted or message.sender_id is None:
        return 0

    chat = message.chat
    recipient_ids = list(
        chat.participants.exclude(id=message.sender_id).values_list("id", flat=True)
    )
    if not recipient_ids:
        return 0

    now = timezone.now()
    muted_ids = set(
        ChatParticipant.objects.filter(chat=chat, user_id__in=recipient_ids)
        .filter(Q(notifications_enabled=False) | Q(mute_until__gt=now))
        .values_list("user_id", flat=True)
    )
    push_off_ids = set(
        get_user_model()
        .objects.filter(id__in=recipient_ids)
        .filter(Q(push_notifications_enabled=False) | Q(notify_on_message=False))
        .values_list("id", flat=True)
    )
    targets = [
        uid
        for uid in recipient_ids
        if uid not in muted_ids
        and uid not in push_off_ids
        and not presence.is_viewing(uid, chat.id)
    ]
    if not targets:
        return 0

    title = message.sender.name or "New message"
    body = _chat_push_body(message)
    data = {
        "type": "chat_message",
        "chat_id": chat.id,
        "message_id": message.id,
        "seq": message.seq,
    }

    sent = 0
    devices = DeviceRegistration.objects.filter(user_id__in=targets, is_active=True)
    for device in devices:
        try:
            if device.token_type == "expo":
                publish_expo_push(device.push_token, title, body, data)
            else:
                send_fcm_push(
                    token=device.push_token, title=title, body=body, data=data
                )
            sent += 1
        except DeviceNotRegisteredError:
            DeviceRegistration.objects.filter(pk=device.pk).update(is_active=False)
        except CircuitBreakerError:
            logger.error("Push circuit breaker open; chat push for message %s stopped", message_id)
            break
        except PushTicketError as exc:
            # e.g. InvalidCredentials: the FCM or APNs key is missing on expo.dev
            ticket = exc.push_response
            logger.error("Expo refused the chat push for device %s: %s %s", device.pk, ticket.message, ticket.details)
        except (PushServerError, RequestsConnectionError, HTTPError):
            logger.warning("Chat push failed for device %s", device.pk, exc_info=True)
        except Exception:
            logger.error("Unexpected chat push error for device %s", device.pk, exc_info=True)
    return sent


# ---------------------------------------------------------------------------
# R2 media housekeeping
# ---------------------------------------------------------------------------

# Uploads never completed, or completed but never used, are removed after this
STALE_UPLOAD_HOURS = 24


@shared_task
def delete_media_objects(keys):
    """Remove objects from the bucket (best effort; failures are logged)."""
    from .services import media_storage

    deleted = 0
    for key in keys:
        try:
            media_storage.delete(key)
            deleted += 1
        except Exception:
            logger.warning("Could not delete media object %s", key, exc_info=True)
    return deleted


@shared_task(autoretry_for=(Exception,), retry_backoff=10, max_retries=5)
def make_media_preview(upload_id):
    """Small copy and blur of an uploaded photo. Storage trouble is retried."""
    from .models import MediaUpload
    from .services import media_previews

    upload = MediaUpload.objects.filter(pk=upload_id).first()
    return bool(upload and media_previews.make_preview(upload))


@shared_task
def purge_deleted_media(limit=500):
    """Delete bucket objects for uploads marked deleted or rejected."""
    from .models import MediaUpload
    from .services import media_storage

    pending = list(
        MediaUpload.objects.filter(status__in=("deleted", "rejected"), purged=False)
        .order_by("created_at")
        .values_list("pk", "object_key", "preview_key")[:limit]
    )
    purged_ids = []
    for pk, key, preview_key in pending:
        try:
            media_storage.delete(key)
            if preview_key:
                media_storage.delete(preview_key)
            purged_ids.append(pk)
        except Exception:
            logger.warning("Could not purge media object %s", key, exc_info=True)
    MediaUpload.objects.filter(pk__in=purged_ids).update(purged=True)
    return len(purged_ids)


@shared_task
def cleanup_stale_media_uploads():
    """Expire abandoned uploads, then purge everything marked for deletion."""
    from datetime import timedelta as _timedelta

    from .models import MediaUpload

    cutoff = timezone.now() - _timedelta(hours=STALE_UPLOAD_HOURS)
    expired = MediaUpload.objects.filter(status="pending", created_at__lt=cutoff).update(
        status="deleted"
    )
    unused = MediaUpload.objects.filter(
        status="ready", attached_at__isnull=True, completed_at__lt=cutoff
    ).update(status="deleted")
    purged = purge_deleted_media()
    return {"expired": expired, "unused": unused, "purged": purged}



# Store outages are retried with backoff; anything else is recorded on the row.
def _store_unavailable():
    from .services.iap.types import StoreUnavailable

    return StoreUnavailable


@shared_task(bind=True, max_retries=8)
def process_store_notification(self, notification_pk):
    """Apply one stored App Store / Google Play notification."""
    from .services.iap.notifications import process

    try:
        process(notification_pk)
    except _store_unavailable() as exc:
        raise self.retry(exc=exc, countdown=min(3600, 60 * 2 ** self.request.retries))


@shared_task(bind=True, max_retries=8)
def consume_google_purchase(self, store_purchase_pk):
    """Consume a credited Google coin purchase so it can't be auto-refunded."""
    from .services.iap.purchases import consume

    try:
        consume(store_purchase_pk)
    except _store_unavailable() as exc:
        raise self.retry(exc=exc, countdown=min(3600, 60 * 2 ** self.request.retries))


@shared_task(bind=True, max_retries=8)
def acknowledge_google_subscription(self, product_id, purchase_token):
    """Acknowledge a Google subscription within Google's 3-day window."""
    from .services.iap import google
    from .services.iap.types import VerificationFailed

    try:
        google.acknowledge_subscription(product_id, purchase_token)
    except VerificationFailed:
        pass  # already acknowledged or gone
    except _store_unavailable() as exc:
        raise self.retry(exc=exc, countdown=min(3600, 60 * 2 ** self.request.retries))


@shared_task
def sweep_google_voided_purchases():
    """Daily backstop: apply Google refunds a missed notification would have reported."""
    from .services.iap.notifications import sweep_google_voided

    return f"applied {sweep_google_voided()} voided purchases"


@shared_task
def expire_stale_coin_holds():
    """Refund likes and private visibility requests nobody decided within 7 days."""
    from .services.match_service import expire_stale_match_requests
    from .services.visibility_services import expire_stale_visibility_requests

    def drain(expire_batch, batch_size=500):
        total = 0
        while True:
            done = expire_batch(batch_size=batch_size)
            total += done
            if done < batch_size:
                return total

    match_requests = drain(expire_stale_match_requests)
    visibility_requests = drain(expire_stale_visibility_requests)
    return f"expired {match_requests} match requests, {visibility_requests} visibility requests"


@shared_task
def recompute_account_health():
    """Hourly: refresh every bondmaker's score and tier (strikes age out here too)."""
    from .services.health_service import recompute_all

    return f"recomputed {recompute_all()} bondmakers"


@shared_task
def rebuild_taste_profile(user_id):
    """A few seconds after a burst of love / pass taps: relearn that seeker's taste."""
    from django.core.cache import cache

    from .services.taste_engine import rebuild

    cache.delete(f"taste:rebuild:{user_id}")
    profile = rebuild(user_id)
    return f"taste {user_id}: {len(profile.weights)} weights"
