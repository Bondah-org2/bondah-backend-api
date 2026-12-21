"""Test doubles for the App Store and Google Play.

Apple: a throwaway certificate chain shaped like Apple's (root, intermediate
with Apple's WWDR marker OID, leaf with the App Store signing OID) signs real
ES256 JWS objects, so the production verifier code runs unmodified; tests
only swap the trusted root and the HTTP client.

Google: canned API responses in the shapes the Play Developer API returns.
"""

import base64
import json
import time
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace
from unittest import mock

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

BUNDLE_ID = "com.bondah.match"
APP_APPLE_ID = 1234567890
PACKAGE = "com.bondah.match"

LEAF_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.11.1")
INTERMEDIATE_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.2.1")


def _cert(subject, issuer_name, public_key, signing_key, *, ca, extra_oid=None):
    from cryptography.x509 import AuthorityKeyIdentifier, SubjectKeyIdentifier

    now = datetime.now(dt_timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(SubjectKeyIdentifier.from_public_key(public_key), critical=False)
        .add_extension(
            AuthorityKeyIdentifier.from_issuer_public_key(signing_key.public_key()), critical=False
        )
    )
    if ca:
        builder = builder.add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True
        )
    if extra_oid is not None:
        builder = builder.add_extension(x509.UnrecognizedExtension(extra_oid, b"\x05\x00"), critical=False)
    return builder.sign(signing_key, hashes.SHA256())


class FakeAppleChain:
    """Root -> intermediate -> leaf, and a signer for App Store style JWS."""

    def __init__(self):
        self.root_key = ec.generate_private_key(ec.SECP256R1())
        self.int_key = ec.generate_private_key(ec.SECP256R1())
        self.leaf_key = ec.generate_private_key(ec.SECP256R1())
        self.root = _cert("Test Root", "Test Root", self.root_key.public_key(), self.root_key, ca=True)
        self.intermediate = _cert(
            "Test WWDR", "Test Root", self.int_key.public_key(), self.root_key, ca=True,
            extra_oid=INTERMEDIATE_OID,
        )
        self.leaf = _cert(
            "Test Signing", "Test WWDR", self.leaf_key.public_key(), self.int_key, ca=False,
            extra_oid=LEAF_OID,
        )

    @property
    def root_der(self) -> bytes:
        return self.root.public_bytes(serialization.Encoding.DER)

    def sign(self, payload: dict) -> str:
        x5c = [
            base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode()
            for c in (self.leaf, self.intermediate, self.root)
        ]
        payload = {"signedDate": int(time.time() * 1000), **payload}
        return jwt.encode(payload, self.leaf_key, algorithm="ES256", headers={"x5c": x5c})


def apple_transaction(*, transaction_id="2000000111", product_id="bondah_coins_20",
                      environment="Production", account_token=None, original=None,
                      tx_type="Consumable", expires=None, revoked=None, price=59990,
                      currency="USD", bundle_id=BUNDLE_ID, quantity=1) -> dict:
    now_ms = int(time.time() * 1000)
    body = {
        "transactionId": transaction_id,
        "originalTransactionId": original or transaction_id,
        "bundleId": bundle_id,
        "productId": product_id,
        "purchaseDate": now_ms,
        "originalPurchaseDate": now_ms,
        "quantity": quantity,
        "type": tx_type,
        "inAppOwnershipType": "PURCHASED",
        "environment": environment,
        "transactionReason": "PURCHASE",
        "storefront": "USA",
        "storefrontId": "143441",
        "price": price,
        "currency": currency,
    }
    if account_token:
        body["appAccountToken"] = account_token
    if expires:
        body["expiresDate"] = int(expires.timestamp() * 1000)
    if revoked:
        body["revocationDate"] = int(revoked.timestamp() * 1000)
        body["revocationReason"] = 0
    return body


class FakeAppleAPI:
    """Stands in for AppStoreServerAPIClient: answers from a dict of signed transactions."""

    def __init__(self, chain: FakeAppleChain):
        self.chain = chain
        self.transactions = {"production": {}, "sandbox": {}}
        self.statuses = {"production": {}, "sandbox": {}}
        self.fail_with = None

    def add(self, tx: dict, env="production"):
        self.transactions[env][str(tx["transactionId"])] = self.chain.sign(tx)

    def set_status(self, original_id, tx: dict, status=1, auto_renew=1, env="production", grace=None):
        renewal = {
            "originalTransactionId": original_id,
            "autoRenewProductId": tx["productId"],
            "productId": tx["productId"],
            "autoRenewStatus": auto_renew,
            "environment": tx["environment"],
        }
        if grace:
            renewal["gracePeriodExpiresDate"] = int(grace.timestamp() * 1000)
        self.statuses[env][str(original_id)] = SimpleNamespace(
            data=[SimpleNamespace(lastTransactions=[SimpleNamespace(
                originalTransactionId=original_id, rawStatus=status,
                signedTransactionInfo=self.chain.sign(tx), signedRenewalInfo=self.chain.sign(renewal),
            )])]
        )

    def client_for(self, env):
        api = self

        class Client:
            def get_transaction_info(self, transaction_id):
                api._maybe_fail()
                signed = api.transactions[env].get(str(transaction_id))
                if signed is None:
                    raise _api_exception(404, 4040010)
                return SimpleNamespace(signedTransactionInfo=signed)

            def get_all_subscription_statuses(self, original_id):
                api._maybe_fail()
                status = api.statuses[env].get(str(original_id))
                if status is None:
                    raise _api_exception(404, 4040005)
                return status

        return Client()

    def _maybe_fail(self):
        if self.fail_with is not None:
            raise self.fail_with

    def patch(self):
        """Patch the App Store client and trusted root for the duration of a test."""
        from dating.services.iap import apple

        apple._client.cache_clear()
        apple._verifier.cache_clear()
        apple._root_certificates.cache_clear()
        return mock.patch.multiple(
            apple,
            _client=self.client_for,
            _root_certificates=lambda: (self.chain.root_der,),
        )


def _api_exception(http, code):
    from appstoreserverlibrary.api_client import APIException

    return APIException(http, code, "test")


def apple_notification(chain, notification_type, tx: dict, subtype=None, environment="Production"):
    body = {
        "notificationType": notification_type,
        "notificationUUID": str(uuid.uuid4()),
        "version": "2.0",
        "data": {
            "environment": environment,
            "appAppleId": APP_APPLE_ID,
            "bundleId": BUNDLE_ID,
            "signedTransactionInfo": chain.sign(tx),
        },
    }
    if subtype:
        body["subtype"] = subtype
    return chain.sign(body)


# ---------------------------------------------------------------- Google


def google_product(*, order_id="GPA.3301-1111-2222-33333", state=0, account_token=None,
                   test=False, consumed=0, quantity=1) -> dict:
    data = {
        "kind": "androidpublisher#productPurchase",
        "purchaseTimeMillis": str(int(time.time() * 1000)),
        "purchaseState": state,
        "consumptionState": consumed,
        "acknowledgementState": 0,
        "regionCode": "US",
        "quantity": quantity,
    }
    if state != 2:
        data["orderId"] = order_id
    if account_token:
        data["obfuscatedExternalAccountId"] = account_token
    if test:
        data["purchaseType"] = 0
    return data


def google_subscription(*, product_id="bondah_pro_monthly", state="SUBSCRIPTION_STATE_ACTIVE",
                        account_token=None, linked=None, order_id="GPA.3301-9999-0000-00000",
                        days=30, auto_renew=True, ack="ACKNOWLEDGEMENT_STATE_PENDING") -> dict:
    expiry = datetime.now(dt_timezone.utc) + timedelta(days=days)
    data = {
        "kind": "androidpublisher#subscriptionPurchaseV2",
        "startTime": datetime.now(dt_timezone.utc).isoformat().replace("+00:00", "Z"),
        "subscriptionState": state,
        "acknowledgementState": ack,
        "lineItems": [{
            "productId": product_id,
            "expiryTime": expiry.isoformat().replace("+00:00", "Z"),
            "autoRenewingPlan": {"autoRenewEnabled": auto_renew},
            "offerDetails": {"basePlanId": "monthly"},
            "latestSuccessfulOrderId": order_id,
        }],
    }
    if account_token:
        data["externalAccountIdentifiers"] = {"obfuscatedExternalAccountId": account_token}
    if linked:
        data["linkedPurchaseToken"] = linked
    return data


class FakeGooglePlay:
    """Stands in for the androidpublisher `purchases` resource."""

    def __init__(self):
        self.products = {}  # token -> ProductPurchase dict
        self.subscriptions = {}  # token -> SubscriptionPurchaseV2 dict
        self.consumed = []
        self.acknowledged = []
        self.voided = []
        self.fail_with = None

    def _run(self, fn):
        play = self

        class Request:
            def execute(self, num_retries=0):
                if play.fail_with is not None:
                    raise play.fail_with
                return fn()

        return Request()

    def resource(self):
        play = self

        def not_found():
            from googleapiclient.errors import HttpError

            raise HttpError(SimpleNamespace(status=404, reason="Not Found"), b"{}")

        class Products:
            def get(self, packageName, productId, token):
                assert packageName == PACKAGE
                return play._run(lambda: play.products[token] if token in play.products else not_found())

            def consume(self, packageName, productId, token):
                return play._run(lambda: play.consumed.append(token) or {})

        class SubsV2:
            def get(self, packageName, token):
                return play._run(
                    lambda: play.subscriptions[token] if token in play.subscriptions else not_found()
                )

        class Subs:
            def acknowledge(self, packageName, subscriptionId, token, body):
                return play._run(lambda: play.acknowledged.append(token) or {})

        class Voided:
            def list(self, **params):
                return play._run(lambda: {"voidedPurchases": play.voided})

        class Purchases:
            def products(self):
                return Products()

            def subscriptionsv2(self):
                return SubsV2()

            def subscriptions(self):
                return Subs()

            def voidedpurchases(self):
                return Voided()

        return Purchases()

    def patch(self):
        from dating.services.iap import google

        return mock.patch.multiple(google, _purchases=self.resource, is_configured=lambda: True)


def pubsub_envelope(data: dict, message_id=None) -> dict:
    return {
        "message": {
            "data": base64.b64encode(json.dumps(data).encode()).decode(),
            "messageId": message_id or uuid.uuid4().hex,
        },
        "subscription": "projects/bondah/subscriptions/play-rtdn",
    }
