"""
Tests for the coin ledger, gifts, and the removal of
client-writable subscription and payment-simulator endpoints (rebuild phase 0).
"""

import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from dating.models import (
    GiftCategory,
    GiftTransaction,
    PlatformSettings,
    SubscriptionPlan,
    UserMatch,
    UserSubscription,
    VirtualGift,
    Wallet,
    WalletTransaction,
)
from dating.services import wallet_service

User = get_user_model()

TEST_OVERRIDES = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    APPLE_BUNDLE_ID="com.bondah.matchmaking",
    GOOGLE_PACKAGE_NAME="com.bondah.matchmaking",
)


def make_user(email, name):
    return User.objects.create_user(email=email, password="Pass123!", name=name)


def balance(user):
    return Wallet.objects.get(user=user).available_balance


@override_settings(**TEST_OVERRIDES)
class LedgerTests(TestCase):
    def setUp(self):
        self.user = make_user("ledger@example.com", "Ledger")

    def test_credit_then_debit(self):
        wallet_service.credit(self.user, 50, kind="purchase", idempotency_key="k1")
        wallet_service.debit(self.user, 20, kind="gift_sent", idempotency_key="k2")
        self.assertEqual(balance(self.user), 30)
        self.assertEqual(WalletTransaction.objects.filter(user=self.user).count(), 2)

    def test_same_key_moves_coins_once(self):
        first = wallet_service.credit(self.user, 50, kind="purchase", idempotency_key="dup")
        second = wallet_service.credit(self.user, 50, kind="purchase", idempotency_key="dup")
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(second.transaction.id, first.transaction.id)
        self.assertEqual(balance(self.user), 50)

    def test_key_used_by_another_account_is_rejected(self):
        other = make_user("other@example.com", "Other")
        wallet_service.credit(self.user, 50, kind="purchase", idempotency_key="shared")
        with self.assertRaises(ValidationError):
            wallet_service.credit(other, 50, kind="purchase", idempotency_key="shared")
        self.assertEqual(balance(other), 0)

    def test_debit_more_than_balance_fails_without_side_effects(self):
        wallet_service.credit(self.user, 5, kind="purchase", idempotency_key="k1")
        with self.assertRaises(wallet_service.InsufficientFunds):
            wallet_service.debit(self.user, 6, kind="gift_sent", idempotency_key="k2")
        self.assertEqual(balance(self.user), 5)
        self.assertFalse(WalletTransaction.objects.filter(idempotency_key="k2").exists())

    def test_rejects_non_positive_amounts_and_missing_key(self):
        with self.assertRaises(ValueError):
            wallet_service.credit(self.user, 0, kind="purchase", idempotency_key="k")
        with self.assertRaises(ValueError):
            wallet_service.credit(self.user, 5, kind="purchase", idempotency_key="")

    def test_database_refuses_negative_balance(self):
        Wallet.objects.get_or_create(user=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Wallet.objects.filter(user=self.user).update(available_balance=-1)

    def test_creates_missing_wallet(self):
        Wallet.objects.filter(user=self.user).delete()
        wallet_service.credit(self.user, 3, kind="purchase", idempotency_key="k")
        self.assertEqual(balance(self.user), 3)


@override_settings(**TEST_OVERRIDES)
class LegacyPurchaseEndpointTests(APITestCase):
    def test_legacy_receipt_endpoint_is_gone(self):
        self.client.force_authenticate(user=make_user("buyer@example.com", "Buyer"))
        self.assertEqual(self.client.post("/api/v1/wallet/purchase_coins/", {}).status_code, 404)

    def test_revenuecat_webhook_is_gone(self):
        self.assertEqual(self.client.post("/api/v1/webhooks/revenuecat/", {}).status_code, 404)


@override_settings(**TEST_OVERRIDES)
class EscrowTests(TestCase):
    def setUp(self):
        self.payer = make_user("payer@example.com", "Payer")
        self.payee = make_user("payee@example.com", "Payee")
        wallet_service.credit(self.payer, 20, kind="purchase", idempotency_key="seed")

    def held(self, amount=5, key="h1"):
        return wallet_service.hold(self.payer, amount, kind="match_request", idempotency_key=key).transaction

    def test_hold_moves_coins_to_locked(self):
        self.held()
        wallet = Wallet.objects.get(user=self.payer)
        self.assertEqual((wallet.available_balance, wallet.locked_balance), (15, 5))

    def test_capture_pays_recipient_once(self):
        hold_tx = self.held()
        self.assertTrue(wallet_service.capture(hold_tx.id, recipient=self.payee))
        self.assertFalse(wallet_service.capture(hold_tx.id, recipient=self.payee))
        self.assertFalse(wallet_service.release(hold_tx.id))
        payer = Wallet.objects.get(user=self.payer)
        self.assertEqual((payer.available_balance, payer.locked_balance), (15, 0))
        self.assertEqual(balance(self.payee), 5)

    def test_release_refunds_once(self):
        hold_tx = self.held()
        self.assertTrue(wallet_service.release(hold_tx.id))
        self.assertFalse(wallet_service.release(hold_tx.id))
        payer = Wallet.objects.get(user=self.payer)
        self.assertEqual((payer.available_balance, payer.locked_balance), (20, 0))

    def test_cannot_hold_more_than_available(self):
        with self.assertRaises(wallet_service.InsufficientFunds):
            self.held(amount=21)


@override_settings(**TEST_OVERRIDES)
class GiftTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.sender = make_user("sender@example.com", "Sender")
        self.recipient = make_user("recipient@example.com", "Recipient")
        category = GiftCategory.objects.create(name="love", display_name="Love")
        self.gift = VirtualGift.objects.create(
            name="Rose", category=category, icon_url="https://example.com/rose.png", cost_bondcoins=10
        )
        wallet_service.credit(self.sender, 100, kind="purchase", idempotency_key="seed")

    def send(self, key=None, **extra):
        self.client.force_authenticate(user=self.sender)
        return self.client.post(
            reverse("send-gift"),
            {
                "receiver_id": self.recipient.id,
                "gift_id": self.gift.id,
                "idempotency_key": key or uuid.uuid4().hex,
                **extra,
            },
            format="json",
        )

    def test_send_charges_sender_and_leaves_catalog_untouched(self):
        response = self.send(quantity=2)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(balance(self.sender), 80)
        gift_tx = GiftTransaction.objects.get()
        self.assertEqual(gift_tx.total_cost, 20)
        self.assertEqual(gift_tx.recipient, self.recipient)
        self.gift.refresh_from_db()
        self.assertTrue(self.gift.is_active)

    def test_retried_send_charges_once(self):
        key = uuid.uuid4().hex
        first = self.send(key=key)
        second = self.send(key=key)
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data["gift_transaction_id"], first.data["gift_transaction_id"])
        self.assertEqual(balance(self.sender), 90)
        self.assertEqual(GiftTransaction.objects.count(), 1)

    def test_cannot_gift_self_missing_user_or_blocked_user(self):
        self.client.force_authenticate(user=self.sender)
        self_gift = self.send(receiver_id=self.sender.id)
        missing = self.send(receiver_id=999999)
        UserMatch.objects.create(user1=self.recipient, user2=self.sender, status="blocked", distance=0)
        blocked = self.send()
        for response in (self_gift, missing, blocked):
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(balance(self.sender), 100)

    def test_insufficient_coins(self):
        response = self.send(quantity=11)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "insufficient_coins")
        self.assertEqual(GiftTransaction.objects.count(), 0)

    def test_convert_uses_admin_percent_and_only_once(self):
        settings_row = PlatformSettings.current()
        settings_row.gift_conversion_percent = 70
        settings_row.save()

        gift_tx_id = self.send().data["gift_transaction_id"]
        self.client.force_authenticate(user=self.recipient)
        url = reverse("convert-gift")

        first = self.client.post(url, {"gift_transaction_id": gift_tx_id}, format="json")
        second = self.client.post(url, {"gift_transaction_id": gift_tx_id}, format="json")

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(first.data["coins_received"], 7)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(balance(self.recipient), 7)

    def test_only_recipient_can_convert(self):
        gift_tx_id = self.send().data["gift_transaction_id"]
        self.client.force_authenticate(user=self.sender)
        response = self.client.post(reverse("convert-gift"), {"gift_transaction_id": gift_tx_id}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_redeemable_gifts_counts_and_coins(self):
        settings_row = PlatformSettings.current()
        settings_row.gift_conversion_percent = 70
        settings_row.save()
        self.send(quantity=2)
        self.send()
        # Out of the catalog, still redeemable by whoever owns one
        self.gift.is_active = False
        self.gift.save()

        self.client.force_authenticate(user=self.recipient)
        data = self.client.get(reverse("redeemable-gifts")).data
        row = next(g for g in data["gifts"] if g["id"] == self.gift.id)
        self.assertEqual((row["owned"], row["coins"], data["total_coins"]), (3, 21, 21))

        self.client.force_authenticate(user=self.sender)
        data = self.client.get(reverse("redeemable-gifts")).data
        self.assertEqual(data["total_coins"], 0)
        self.assertNotIn(self.gift.id, [g["id"] for g in data["gifts"]])

    def test_redeem_rounds_each_gift_down_and_pays_once(self):
        settings_row = PlatformSettings.current()
        settings_row.gift_conversion_percent = 75
        settings_row.save()
        self.send()
        self.send()
        self.client.force_authenticate(user=self.recipient)
        preview = self.client.get(reverse("redeemable-gifts")).data["total_coins"]

        first = self.client.post(reverse("redeem-gifts"), {}, format="json")
        second = self.client.post(reverse("redeem-gifts"), {}, format="json")

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual((preview, first.data["coins_received"], first.data["gifts_redeemed"]), (14, 14, 2))
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(balance(self.recipient), 14)
        self.assertEqual(
            list(GiftTransaction.objects.values_list("converted_coins", "status")),
            [(7, "received"), (7, "received")],
        )

    def test_redeem_one_kind_leaves_other_gifts_and_other_people(self):
        other = VirtualGift.objects.create(name="Pearl", category=self.gift.category, cost_bondcoins=20)
        self.send()
        self.send(gift_id=other.id)

        self.client.force_authenticate(user=self.sender)
        refused = self.client.post(reverse("redeem-gifts"), {"gift_id": other.id}, format="json")
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

        self.client.force_authenticate(user=self.recipient)
        response = self.client.post(reverse("redeem-gifts"), {"gift_id": other.id}, format="json")
        self.assertEqual(response.data["gifts_redeemed"], 1)
        self.assertEqual(GiftTransaction.objects.get(converted_at__isnull=True).gift, self.gift)

    def test_redeem_after_converting_one_gift_singly(self):
        first_id = self.send().data["gift_transaction_id"]
        self.send()
        self.client.force_authenticate(user=self.recipient)
        single = self.client.post(reverse("convert-gift"), {"gift_transaction_id": first_id}, format="json")
        rest = self.client.post(reverse("redeem-gifts"), {}, format="json")
        self.assertEqual(
            balance(self.recipient), single.data["coins_received"] + rest.data["coins_received"]
        )
        self.assertEqual(rest.data["gifts_redeemed"], 1)

    def test_received_gifts_list(self):
        self.send()
        self.client.force_authenticate(user=self.recipient)
        response = self.client.get(reverse("received-gifts"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["gift_name"], "Rose")


@override_settings(**TEST_OVERRIDES)
class SubscriptionLockdownTests(APITestCase):
    def setUp(self):
        self.user = make_user("sub@example.com", "Sub")
        self.plan = SubscriptionPlan.objects.create(
            name="pro", display_name="Bondah Pro", price_bondcoins=100, price_usd=Decimal("9.99")
        )
        self.client.force_authenticate(user=self.user)

    def test_client_cannot_create_a_subscription(self):
        response = self.client.post(reverse("user-subscriptions"), {"plan": self.plan.id}, format="json")
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertFalse(UserSubscription.objects.exists())

    def test_client_cannot_extend_or_delete_a_subscription(self):
        from django.utils import timezone

        sub = UserSubscription.objects.create(
            user=self.user, plan=self.plan, status="expired", end_date=timezone.now()
        )
        url = reverse("user-subscription-detail", kwargs={"pk": sub.id})
        patch_response = self.client.patch(url, {"status": "active", "end_date": "2099-01-01T00:00:00Z"}, format="json")
        delete_response = self.client.delete(url)
        self.assertEqual(patch_response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(delete_response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        sub.refresh_from_db()
        self.assertEqual(sub.status, "expired")

    def test_payment_simulator_endpoints_are_gone(self):
        self.assertEqual(self.client.post("/api/v1/payments/process/", {}).status_code, 404)
        self.assertEqual(self.client.post("/api/v1/payments/refund/1/", {}).status_code, 404)
        self.assertEqual(self.client.post("/api/v1/payments/webhooks/stripe/", {}).status_code, 404)


@override_settings(**TEST_OVERRIDES)
class SwipeDeckShapeTests(APITestCase):
    def test_user_without_country_gets_an_empty_page_not_a_bare_message(self):
        user = make_user("nocountry@example.com", "NoCountry")
        self.client.force_authenticate(user=user)
        response = self.client.get(reverse("user-swipe-deck"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["results"], [])
        self.assertEqual(response.data["reason"], "location_required")
