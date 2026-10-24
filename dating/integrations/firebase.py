"""
Firebase utilities for the dating app.
Handles authentication, Firestore operations, and Firebase Cloud Messaging.
"""

import json
import threading

import firebase_admin
from firebase_admin import auth, firestore, messaging
from django.conf import settings
import logging
from firebase_admin import credentials
from ..models import DeviceRegistration
from firebase_admin.exceptions import FirebaseError
from .circuit_breakers import firebase_breaker

logger = logging.getLogger(__name__)

_db = None
_init_lock = threading.Lock()


class FirebaseUnavailable(Exception):
    """Google's signing keys or the credentials could not be loaded."""


def get_app():
    """The default Firebase app, created from the service account on first use."""
    try:
        return firebase_admin.get_app()
    except ValueError:
        pass
    with _init_lock:
        try:
            return firebase_admin.get_app()
        except ValueError:
            if settings.FIREBASE_CREDENTIALS_JSON:
                cred = credentials.Certificate(json.loads(settings.FIREBASE_CREDENTIALS_JSON))
            else:
                cred = credentials.Certificate(settings.FIREBASE_CREDENTIALS_PATH)
            return firebase_admin.initialize_app(cred)


def verify_sign_in_token(id_token: str) -> dict | None:
    """
    Claims of a Firebase ID token issued to this project, or None if the token
    is forged, expired, revoked or meant for another project. firebase-admin
    checks the signature, the audience (our project id) and the issuer.
    """
    try:
        app = get_app()
    except (ValueError, OSError) as exc:
        logger.error("Firebase credentials could not be loaded: %s", exc)
        raise FirebaseUnavailable from exc
    try:
        return auth.verify_id_token(id_token, app=app, clock_skew_seconds=10)
    except auth.CertificateFetchError as exc:
        logger.warning("Could not fetch Firebase signing keys: %s", exc)
        raise FirebaseUnavailable from exc
    except (auth.InvalidIdTokenError, auth.ExpiredIdTokenError, auth.RevokedIdTokenError,
            auth.UserDisabledError, ValueError):
        return None


def get_firestore_client():
    """Get Firestore client with lazy initialization"""
    global _db
    if _db is None:
        _db = firestore.client(app=get_app())
    return _db


def ensure_firestore_user_document(uid, user):
    """
    Ensure a Firestore user document exists for this UID.
    Idempotent: safe to call anytime.
    """
    try:
        db = get_firestore_client()
        doc_ref = db.collection("users").document(uid)
        doc = doc_ref.get()

        if not doc.exists:
            doc_ref.set(
                {
                    "email": user.email,
                    "name": user.name,
                    "bio": "",
                    "interests": [],
                    "photos": [],
                    "created_at": firestore.SERVER_TIMESTAMP,
                }
            )
    except Exception as e:
        logger.error(f"Error ensuring Firestore user document: {e}")


def get_user_profile_from_firestore(uid):
    try:
        db = get_firestore_client()
        doc_ref = db.collection("users").document(uid)
        doc = doc_ref.get(timeout=3)

        if doc.exists:
            return doc.to_dict()

        return None

    except Exception as e:
        logger.error(f"Error fetching user profile from Firestore: {e}")
        return None


def update_user_profile_in_firestore(uid, data):
    """
    Update user profile in Firestore.
    Data should be a dict of fields to update.
    """
    try:
        db = get_firestore_client()
        doc_ref = db.collection("users").document(uid)
        doc_ref.set(data, merge=True)  # Merge to update existing fields
        return True
    except Exception as e:
        logger.error(f"Error updating user profile in Firestore: {e}")
        return False


@firebase_breaker
def send_push_notification(token, title, body, data=None):
    if not token:
        return None

    try:
        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data={k: str(v) for k, v in (data or {}).items()},
            token=token,
        )

        return messaging.send(message, app=get_app())

    except FirebaseError as e:
        error_str = str(e)

        #  Handle invalid tokens
        if "registration-token-not-registered" in error_str:
            DeviceRegistration.objects.filter(push_token=token).update(
                is_active=False
            )

        logger.error(f"FCM error: {e}")
        return None


def get_matches_for_user(uid):
    """
    Retrieve matches for a user from Firestore.
    """
    try:
        db = get_firestore_client()
        matches = []
        query = db.collection("matches").where("user1", "==", uid).stream()
        for doc in query:
            matches.append(doc.to_dict())
        query2 = db.collection("matches").where("user2", "==", uid).stream()
        for doc in query2:
            matches.append(doc.to_dict())
        return matches
    except Exception as e:
        logger.error(f"Error fetching matches: {e}")
        return []


def init_firebase():
    return get_app()
