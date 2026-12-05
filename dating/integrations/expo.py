"""Expo push service: the app registers Expo tokens, Expo hands pushes to FCM and APNs."""

import logging
from typing import Optional

from exponent_server_sdk import DeviceNotRegisteredError, PushServerError, PushTicketError

from ..models import DeviceRegistration

logger = logging.getLogger(__name__)

# There is one Celery worker: a hung request must not hold up every other task
TIMEOUT_SECONDS = 10
# The channel the app creates on Android (src/notifications/push.ts)
ANDROID_CHANNEL = "default"


def publish(token: str, title: str, body: str, data: Optional[dict] = None):
    """Send one push and return Expo's ticket; raises when Expo refuses it.

    Expo answers 200 even when it can't deliver (no FCM key, app uninstalled),
    so the ticket has to be checked. High priority wakes a sleeping Android phone.
    """
    from exponent_server_sdk import PushClient, PushMessage

    ticket = PushClient(timeout=TIMEOUT_SECONDS).publish(
        PushMessage(
            to=token,
            title=title,
            body=body,
            data=data,
            sound="default",
            priority="high",
            channel_id=ANDROID_CHANNEL,
        )
    )
    ticket.validate_response()
    return ticket


def send_push_notification(token: str, title: str, body: str, data: Optional[dict] = None):
    """Send one push. Returns the ticket, or None when it was not accepted (logged)."""
    if not token:
        return None
    try:
        return publish(token, title, body, data)
    except DeviceNotRegisteredError:
        # The app was uninstalled; it registers again if it comes back
        DeviceRegistration.objects.filter(push_token=token, is_active=True).update(is_active=False)
        logger.info("Expo push token is no longer registered, device switched off")
    except PushTicketError as exc:
        # e.g. InvalidCredentials: the FCM or APNs key is missing on expo.dev
        ticket = exc.push_response
        logger.error("Expo refused a push: %s %s", ticket.message, ticket.details)
    except PushServerError as exc:
        logger.error("Expo push request failed: %s %s", exc, exc.errors)
    except Exception:
        logger.error("Expo push could not be sent", exc_info=True)
    return None
