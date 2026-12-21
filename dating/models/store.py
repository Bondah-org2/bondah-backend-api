"""Direct App Store / Google Play purchases.

StoreAccount gives every user an opaque UUID that the app passes to the store
(Apple appAccountToken, Google obfuscatedAccountId). The store returns it in
its own signed or server-fetched purchase record, so the server knows which
Bondah account paid without trusting the app.

StorePurchase is the audit row for every store transaction the server has
seen: coins or a subscription period. Coins are credited through the wallet
ledger (WalletTransaction) and the credit row is linked here.

StoreNotification is every server-to-server message from Apple (App Store
Server Notifications V2) or Google (Real-time developer notifications),
stored before processing so redeliveries are recognised and failures can be
replayed from admin.
"""

import uuid

from django.db import models

from .bondcoin import BondcoinPackage, WalletTransaction
from .subscriptions import SubscriptionPlan
from .users import User

STORE_CHOICES = [("apple", "Apple App Store"), ("google", "Google Play")]
ENVIRONMENT_CHOICES = [("production", "Production"), ("sandbox", "Sandbox")]


class StoreAccount(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="store_account")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user_id} {self.token}"


class StorePurchase(models.Model):
    KIND_CHOICES = [("coins", "Coins"), ("subscription", "Subscription")]
    STATUS_CHOICES = [
        ("pending", "Pending payment"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
        ("rejected", "Rejected"),
    ]
    VERIFICATION_CHOICES = [
        ("verified", "Verified"),
        ("failed", "Failed"),
    ]
    REFUND_CHOICES = [
        ("none", "None"),
        ("refunded", "Refunded"),
        ("reversed", "Refund reversed"),
    ]
    PRICE_SOURCE_CHOICES = [
        ("store", "Reported by the store"),
        ("catalog", "Bondah catalog price (store did not report one)"),
    ]

    # Who the store says paid. Null after the account is deleted (row kept).
    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="store_purchases"
    )
    # Who sent it to the server (differs when another account on the same
    # device synced an unfinished purchase).
    submitted_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    store = models.CharField(max_length=10, choices=STORE_CHOICES)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    environment = models.CharField(max_length=20, choices=ENVIRONMENT_CHOICES, default="production")

    product_id = models.CharField(max_length=120)
    package = models.ForeignKey(
        BondcoinPackage, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    plan = models.ForeignKey(
        SubscriptionPlan, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    # Apple transactionId / Google orderId. Empty only while a Google
    # purchase is still pending (no order yet).
    transaction_id = models.CharField(max_length=128, blank=True, default="")
    # Apple originalTransactionId / Google purchase token chain head.
    original_transaction_id = models.CharField(max_length=255, blank=True, default="")
    # Google purchase token (needed to consume, acknowledge and re-check).
    # Never returned by the public API.
    purchase_token = models.TextField(blank=True, default="")
    token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    account_token = models.UUIDField(null=True, blank=True)

    quantity = models.PositiveIntegerField(default=1)
    coins = models.PositiveIntegerField(default=0)
    price_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True, default="")
    price_source = models.CharField(max_length=10, choices=PRICE_SOURCE_CHOICES, default="store")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    verification_status = models.CharField(
        max_length=20, choices=VERIFICATION_CHOICES, default="verified"
    )
    refund_status = models.CharField(max_length=20, choices=REFUND_CHOICES, default="none")
    failure_reason = models.CharField(max_length=255, blank=True, default="")

    ledger_transaction = models.ForeignKey(
        WalletTransaction, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # Google one-time purchases are consumed by the server once credited.
    consumed_at = models.DateTimeField(null=True, blank=True)

    purchased_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["store", "original_transaction_id"]),
        ]
        constraints = [
            # One row per store transaction: a replayed receipt finds this row.
            models.UniqueConstraint(
                fields=["store", "transaction_id"],
                condition=~models.Q(transaction_id=""),
                name="unique_store_purchase_transaction",
            ),
            # A Google coin purchase token is one purchase (subscription
            # tokens repeat across renewals, so they are not covered).
            models.UniqueConstraint(
                fields=["store", "token_hash"],
                condition=models.Q(kind="coins") & ~models.Q(token_hash=""),
                name="unique_store_coin_purchase_token",
            ),
            models.CheckConstraint(
                condition=models.Q(coins__gte=0) & models.Q(quantity__gte=1),
                name="store_purchase_amounts_valid",
            ),
        ]

    def __str__(self):
        return f"{self.store} {self.kind} {self.product_id} {self.transaction_id} ({self.status})"


class StoreNotification(models.Model):
    STATUS_CHOICES = [
        ("received", "Received"),
        ("processed", "Processed"),
        ("ignored", "Ignored"),
        ("failed", "Failed"),
    ]

    store = models.CharField(max_length=10, choices=STORE_CHOICES)
    # Apple notificationUUID / Pub/Sub messageId.
    notification_id = models.CharField(max_length=100)
    notification_type = models.CharField(max_length=60, db_index=True)
    subtype = models.CharField(max_length=60, blank=True, default="")
    environment = models.CharField(max_length=20, blank=True, default="")
    user = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # The verified, decoded message (signed blobs decoded, tokens kept for
    # replay). Admin only.
    payload = models.JSONField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="received")
    error = models.TextField(blank=True, default="")
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [models.Index(fields=["status", "received_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["store", "notification_id"], name="unique_store_notification"
            ),
        ]

    def __str__(self):
        return f"{self.store} {self.notification_type} {self.notification_id} ({self.status})"
