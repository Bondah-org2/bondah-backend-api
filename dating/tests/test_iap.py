"""
Direct App Store / Google Play purchases: server verification, crediting
exactly once, ownership, pending and cancelled purchases, store outages,
app restarts (sync), store notifications (refunds, renewals) and webhook
authentication.

Apple data is signed with a throwaway certificate chain and checked by the
real verifier; Google answers are canned Play Developer API responses.
These prove the server logic, not the store setup: real sandbox purchases
are still needed on both platforms (docs/IN_APP_PURCHASES.md).
"""

import threading
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from dating.models import (
    BondcoinPackage,
    RevenueRecord,
    StoreAccount,
    StoreNotification,
    StorePurchase,
    UserSubscription,
    Wallet,
    WalletTransaction,
)
from dating.services import wallet_service
from dating.services.iap import purchases
from dating.services.iap.types import StoreUnavailable
from dating.services.subscription_service import entitlements_for

from .iap_fakes import (
    APP_APPLE_ID,
    BUNDLE_ID,
    PACKAGE,
    FakeAppleAPI,
    FakeAppleChain,
    FakeGooglePlay,
    apple_notification,
    apple_transaction,
    google_product,
    google_subscription,
    pubsub_envelope,
)

User = get_user_model()

IAP_SETTINGS = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    IAP_ALLOW_SANDBOX=False,
    IAP_STORE_FEE_RATE="0.15",
    APPLE_BUNDLE_ID=BUNDLE_ID,
    APPLE_APP_APPLE_ID=str(APP_APPLE_ID),
    APPLE_IAP_ONLINE_CHECKS=False,
    GOOGLE_PLAY_PACKAGE_NAME=PACKAGE,
    GOOGLE_RTDN_AUDIENCE="https://api.example.com/api/v1/webhooks/google/",
    GOOGLE_RTDN_SERVICE_ACCOUNT="rtdn@bondah.iam.gserviceaccount.com",
)


def make_user(email, name="Buyer"):
    return User.objects.create_user(email=email, password="Pass123!", name=name)


def balance(user):
    return Wallet.objects.get_or_create(user=user)[0].available_balance


def token_for(user):
    return purchases.account_token_for(user)


class StoreTestMixin:
    """Fake stores, patched for every test."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.chain = FakeAppleChain()
        self.apple = FakeAppleAPI(self.chain)
        self.play = FakeGooglePlay()
        for patcher in (self.apple.patch(), self.play.patch()):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = make_user("buyer@example.com")
        self.client.force_authenticate(user=self.user)

    def verify(self, client=None, **body):
        client = client or self.client
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(reverse("iap-verify"), body, format="json")

    def verify_apple(self, transaction_id, client=None):
        return self.verify(client, platform="ios", transaction_id=transaction_id)

    def verify_google(self, product_id, token, client=None):
        return self.verify(client, platform="android", product_id=product_id, purchase_token=token)


@override_settings(**IAP_SETTINGS)
class CatalogTests(APITestCase):
    def test_packages_are_five_to_one_hundred_at_three_dollars(self):
        user = make_user("c@example.com")
        self.client.force_authenticate(user=user)
        response = self.client.get(reverse("bondcoin-packages"), {"page_size": 50})
        rows = response.data["results"]
        self.assertEqual([r["bondcoin_amount"] for r in rows], [5, 10, 20, 30, 50, 100])
        for row in rows:
            self.assertEqual(Decimal(row["price_usd"]), Decimal(3) * row["bondcoin_amount"])
            self.assertEqual(row["google_product_id"], f"bondah_coins_{row['bondcoin_amount']}")
        self.assertFalse(BondcoinPackage.objects.get(apple_product_id="bondah_coins_2000").is_active)

    def test_like_costs_five_coins(self):
        from dating.services.match_service import LIKE_COST

        self.assertEqual(LIKE_COST, 5)

    def test_config_gives_a_stable_account_token(self):
        user = make_user("t@example.com")
        self.client.force_authenticate(user=user)
        first = self.client.get(reverse("iap-config")).data["account_token"]
        second = self.client.get(reverse("iap-config")).data["account_token"]
        self.assertEqual(first, second)
        self.assertEqual(str(StoreAccount.objects.get(user=user).token), first)

    def test_endpoints_need_login(self):
        self.assertIn(self.client.get(reverse("iap-config")).status_code, (401, 403))
        self.assertIn(self.client.post(reverse("iap-verify"), {}).status_code, (401, 403))


@override_settings(**IAP_SETTINGS)
class AppleCoinPurchaseTests(StoreTestMixin, APITestCase):
    def test_verified_purchase_credits_catalog_coins_once(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user)))

        first = self.verify_apple("2000000111")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["status"], "credited")
        self.assertTrue(first.data["finish"])
        self.assertEqual(first.data["coins"], 20)
        self.assertEqual(first.data["wallet"]["available_balance"], 20)

        replay = self.verify_apple("2000000111")
        self.assertEqual(replay.data["status"], "already_processed")
        self.assertTrue(replay.data["finish"])
        self.assertEqual(balance(self.user), 20)

        row = StorePurchase.objects.get()
        self.assertEqual((row.store, row.kind, row.status, row.coins), ("apple", "coins", "completed", 20))
        self.assertEqual((row.price_amount, row.currency, row.price_source), (Decimal("59.99"), "USD", "store"))
        self.assertEqual(row.verification_status, "verified")
        self.assertIsNotNone(row.verified_at)
        self.assertEqual(WalletTransaction.objects.filter(payment_method="purchase").count(), 1)
        record = RevenueRecord.objects.get()
        self.assertEqual(record.store_fee_usd, Decimal("9.00"))
        self.assertEqual(record.coins_awarded, 20)

    def test_quantity_multiplies_catalog_coins(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user), quantity=3))
        self.verify_apple("2000000111")
        self.assertEqual(balance(self.user), 60)

    def test_forged_signature_is_rejected(self):
        other_chain = FakeAppleChain()
        self.apple.transactions["production"]["2000000111"] = other_chain.sign(
            apple_transaction(account_token=token_for(self.user))
        )
        response = self.verify_apple("2000000111")
        self.assertEqual(response.data["status"], "rejected")
        self.assertEqual(response.data["detail"], "invalid_signature")
        self.assertFalse(response.data["finish"])
        self.assertEqual(balance(self.user), 0)

    def test_other_apps_transaction_is_rejected(self):
        self.apple.add(apple_transaction(bundle_id="com.someone.else"))
        response = self.verify_apple("2000000111")
        self.assertEqual(response.data["status"], "rejected")
        self.assertEqual(response.data["detail"], "wrong_app")
        self.assertEqual(balance(self.user), 0)

    def test_unknown_transaction_is_rejected(self):
        response = self.verify_apple("999")
        self.assertEqual(response.data["detail"], "transaction_not_found")
        self.assertEqual(balance(self.user), 0)

    def test_sandbox_rejected_unless_allowed(self):
        tx = apple_transaction(environment="Sandbox", account_token=token_for(self.user))
        self.apple.add(tx, env="sandbox")
        response = self.verify_apple("2000000111")
        self.assertEqual((response.data["status"], response.data["detail"]), ("rejected", "sandbox_not_allowed"))
        self.assertTrue(response.data["finish"])
        self.assertEqual(balance(self.user), 0)

        with override_settings(IAP_ALLOW_SANDBOX=True):
            from dating.services.iap import apple

            apple._verifier.cache_clear()
            response = self.verify_apple("2000000111")
        self.assertEqual(response.data["status"], "credited")
        row = StorePurchase.objects.get()
        self.assertEqual(row.environment, "sandbox")
        self.assertFalse(RevenueRecord.objects.exists())  # test money is not revenue

    def test_store_outage_means_retry_and_nothing_credited(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user)))
        self.apple.fail_with = OSError("connection reset")
        response = self.verify_apple("2000000111")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["status"], "retry")
        self.assertFalse(response.data["finish"])
        self.assertEqual(balance(self.user), 0)

        self.apple.fail_with = None  # network back: the app retries
        self.assertEqual(self.verify_apple("2000000111").data["status"], "credited")
        self.assertEqual(balance(self.user), 20)

    def test_refunded_before_credit_is_never_credited(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user), revoked=timezone.now()))
        response = self.verify_apple("2000000111")
        self.assertEqual((response.data["status"], response.data["detail"]), ("rejected", "refunded"))
        self.assertTrue(response.data["finish"])
        self.assertEqual(balance(self.user), 0)

    def test_unknown_product_stays_open(self):
        self.apple.add(apple_transaction(product_id="bondah_coins_77777"))
        response = self.verify_apple("2000000111")
        self.assertEqual((response.data["status"], response.data["detail"]), ("retry", "unknown_product"))
        self.assertFalse(response.data["finish"])

    def test_coin_amount_and_status_from_client_are_ignored(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user)))
        self.verify(platform="ios", transaction_id="2000000111", coins=99999, status="credited",
                    bondcoin_amount=5000)
        self.assertEqual(balance(self.user), 20)

    def test_invalid_input(self):
        self.assertEqual(self.verify(platform="ios").status_code, 400)
        self.assertEqual(self.verify(platform="ios", transaction_id="abc").status_code, 400)
        self.assertEqual(self.verify(platform="web", transaction_id="1").status_code, 400)


@override_settings(**IAP_SETTINGS)
class OwnershipTests(StoreTestMixin, APITestCase):
    def test_replay_by_another_account_credits_only_the_owner(self):
        self.apple.add(apple_transaction(account_token=token_for(self.user)))
        thief = make_user("thief@example.com")
        thief_client = APIClient()
        thief_client.force_authenticate(user=thief)

        response = self.verify_apple("2000000111", client=thief_client)
        self.assertEqual(response.data["status"], "credited_other_account")
        self.assertEqual(response.data["coins"], 0)
        self.assertEqual(balance(thief), 0)
        self.assertEqual(balance(self.user), 20)

        again = self.verify_apple("2000000111", client=thief_client)
        self.assertEqual(again.data["status"], "already_processed")
        self.assertEqual(balance(self.user), 20)
        row = StorePurchase.objects.get()
        self.assertEqual((row.user, row.submitted_by), (self.user, thief))

    def test_purchase_without_account_token_goes_to_the_submitter(self):
        self.play.products["tok-1"] = google_product()
        self.verify_google("bondah_coins_10", "tok-1")
        self.assertEqual(balance(self.user), 10)


@override_settings(**IAP_SETTINGS)
class GoogleCoinPurchaseTests(StoreTestMixin, APITestCase):
    def test_verified_purchase_credits_and_server_consumes(self):
        self.play.products["tok-1"] = google_product(account_token=token_for(self.user))
        response = self.verify_google("bondah_coins_10", "tok-1")
        self.assertEqual(response.data["status"], "credited")
        self.assertTrue(response.data["finish"])
        self.assertEqual(balance(self.user), 10)
        self.assertEqual(self.play.consumed, ["tok-1"])
        row = StorePurchase.objects.get()
        self.assertIsNotNone(row.consumed_at)
        self.assertEqual(row.transaction_id, "GPA.3301-1111-2222-33333")
        self.assertEqual((row.price_amount, row.currency, row.price_source), (Decimal("30.00"), "USD", "catalog"))

    def test_duplicate_token_credits_once(self):
        self.play.products["tok-1"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-1")
        response = self.verify_google("bondah_coins_10", "tok-1")
        self.assertEqual(response.data["status"], "already_processed")
        self.assertEqual(balance(self.user), 10)
        self.assertEqual(StorePurchase.objects.count(), 1)

    def test_token_for_another_product_is_rejected(self):
        response = self.verify_google("bondah_coins_10", "no-such-token")
        self.assertEqual((response.data["status"], response.data["detail"]), ("rejected", "purchase_not_found"))
        self.assertEqual(balance(self.user), 0)

    def test_pending_purchase_waits_then_credits(self):
        self.play.products["tok-p"] = google_product(state=2, account_token=token_for(self.user))
        response = self.verify_google("bondah_coins_50", "tok-p")
        self.assertEqual(response.data["status"], "pending")
        self.assertFalse(response.data["finish"])
        self.assertEqual(balance(self.user), 0)
        self.assertEqual(StorePurchase.objects.get().status, "pending")

        self.play.products["tok-p"] = google_product(state=0, account_token=token_for(self.user))
        self.assertEqual(self.verify_google("bondah_coins_50", "tok-p").data["status"], "credited")
        self.assertEqual(balance(self.user), 50)
        self.assertEqual(StorePurchase.objects.count(), 1)

    def test_cancelled_purchase_is_never_credited(self):
        self.play.products["tok-c"] = google_product(state=1, account_token=token_for(self.user))
        response = self.verify_google("bondah_coins_50", "tok-c")
        self.assertEqual((response.data["status"], response.data["detail"]), ("rejected", "cancelled"))
        self.assertTrue(response.data["finish"])
        self.assertEqual(balance(self.user), 0)

    def test_license_tester_purchase_is_sandbox(self):
        self.play.products["tok-t"] = google_product(test=True, account_token=token_for(self.user))
        response = self.verify_google("bondah_coins_10", "tok-t")
        self.assertEqual(response.data["detail"], "sandbox_not_allowed")
        self.assertEqual(balance(self.user), 0)

    def test_play_outage_is_retried(self):
        from googleapiclient.errors import HttpError
        from types import SimpleNamespace

        self.play.products["tok-1"] = google_product(account_token=token_for(self.user))
        self.play.fail_with = HttpError(SimpleNamespace(status=503, reason="Unavailable"), b"{}")
        response = self.verify_google("bondah_coins_10", "tok-1")
        self.assertEqual((response.status_code, response.data["status"]), (503, "retry"))
        self.assertEqual(balance(self.user), 0)

    def test_purchase_pays_off_coin_debt_first(self):
        Wallet.objects.update_or_create(user=self.user, defaults={"coin_debt": 4})
        self.play.products["tok-1"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-1")
        wallet = Wallet.objects.get(user=self.user)
        self.assertEqual((wallet.available_balance, wallet.coin_debt), (6, 0))


@override_settings(**IAP_SETTINGS)
class SyncTests(StoreTestMixin, APITestCase):
    """The app restarts with unfinished transactions and sends them all."""

    def test_sync_reports_what_to_finish(self):
        token = token_for(self.user)
        self.apple.add(apple_transaction(transaction_id="1", account_token=token))
        self.apple.add(apple_transaction(transaction_id="2", product_id="bondah_coins_5", account_token=token))
        self.play.products["tok-p"] = google_product(state=2, account_token=token)
        self.verify_apple("1")  # credited before the app was killed, never finished

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("iap-sync"), {"purchases": [
                {"platform": "ios", "transaction_id": "1"},
                {"platform": "ios", "transaction_id": "2"},
                {"platform": "android", "product_id": "bondah_coins_10", "purchase_token": "tok-p"},
            ]}, format="json")
        self.assertEqual(response.status_code, 200)
        statuses = [(r["status"], r["finish"]) for r in response.data["results"]]
        self.assertEqual(statuses, [("already_processed", True), ("credited", True), ("pending", False)])
        self.assertEqual(response.data["wallet"]["available_balance"], 25)

    def test_sync_is_limited(self):
        items = [{"platform": "ios", "transaction_id": str(i)} for i in range(26)]
        response = self.client.post(reverse("iap-sync"), {"purchases": items}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_history_never_exposes_tokens(self):
        self.play.products["tok-secret"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-secret")
        response = self.client.get(reverse("iap-purchases"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertNotIn("tok-secret", str(response.data))
        self.assertNotIn("purchase_token", response.data["results"][0])

    def test_history_is_only_the_users_own(self):
        self.play.products["tok-1"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-1")
        other = make_user("other@example.com")
        self.client.force_authenticate(user=other)
        self.assertEqual(self.client.get(reverse("iap-purchases")).data["results"], [])


@override_settings(**IAP_SETTINGS)
class AppleNotificationTests(StoreTestMixin, APITestCase):
    def post(self, signed):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("apple-notifications"), {"signedPayload": signed}, format="json")

    def buy(self, spent=0):
        tx = apple_transaction(account_token=token_for(self.user))
        self.apple.add(tx)
        self.verify_apple("2000000111")
        if spent:
            wallet_service.debit(self.user, spent, kind="gift_sent", idempotency_key="spend")
        return tx

    def test_refund_takes_back_whats_left_records_debt_and_is_idempotent(self):
        tx = self.buy(spent=15)
        refund = apple_notification(self.chain, "REFUND", {**tx, "revocationDate": 1})
        self.assertEqual(self.post(refund).status_code, 200)
        self.assertEqual(self.post(refund).status_code, 200)  # redelivered: stored once

        wallet = Wallet.objects.get(user=self.user)
        self.assertEqual((wallet.available_balance, wallet.coin_debt), (0, 15))
        self.assertEqual(StoreNotification.objects.count(), 1)
        self.assertEqual(StoreNotification.objects.get().status, "processed")
        row = StorePurchase.objects.get()
        self.assertEqual(row.refund_status, "refunded")
        self.assertEqual(WalletTransaction.objects.filter(payment_method="store_refund").count(), 1)

    def test_refund_reversed_restores_coins(self):
        tx = self.buy(spent=15)
        self.post(apple_notification(self.chain, "REFUND", {**tx, "revocationDate": 1}))
        self.post(apple_notification(self.chain, "REFUND_REVERSED", tx))
        wallet = Wallet.objects.get(user=self.user)
        self.assertEqual((wallet.available_balance, wallet.coin_debt), (5, 0))
        self.assertEqual(StorePurchase.objects.get().refund_status, "reversed")

    def test_refund_of_purchase_never_credited_is_ignored(self):
        tx = apple_transaction(transaction_id="555")
        self.post(apple_notification(self.chain, "REFUND", tx))
        self.assertEqual(StoreNotification.objects.get().status, "ignored")
        self.assertEqual(Wallet.objects.get_or_create(user=self.user)[0].coin_debt, 0)

    def test_forged_notification_is_refused(self):
        forged = apple_notification(FakeAppleChain(), "REFUND", apple_transaction())
        self.assertEqual(self.post(forged).status_code, 400)
        self.assertFalse(StoreNotification.objects.exists())

    def test_garbage_is_refused(self):
        self.assertEqual(self.post("not-a-jws").status_code, 400)
        response = self.client.post(reverse("apple-notifications"), {}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_sandbox_notification_refused_in_production(self):
        tx = apple_transaction(environment="Sandbox")
        self.assertEqual(self.post(apple_notification(self.chain, "REFUND", tx, environment="Sandbox")).status_code, 400)

    def test_renewal_notification_refreshes_subscription(self):
        token = token_for(self.user)
        now = timezone.now()
        tx = apple_transaction(transaction_id="70", product_id="bondah_pro_monthly",
                               tx_type="Auto-Renewable Subscription", account_token=token,
                               expires=now + timedelta(days=30))
        self.apple.add(tx)
        self.apple.set_status("70", tx)
        self.verify_apple("70")
        self.assertEqual(entitlements_for(self.user).tier, "pro")

        renewed = {**tx, "transactionId": "71", "expiresDate": int((now + timedelta(days=60)).timestamp() * 1000)}
        self.apple.set_status("70", renewed)
        self.post(apple_notification(self.chain, "DID_RENEW", renewed))
        sub = UserSubscription.objects.get()
        self.assertGreater(sub.end_date, now + timedelta(days=59))
        self.assertEqual(StorePurchase.objects.filter(kind="subscription").count(), 2)

        self.apple.set_status("70", renewed, status=5)  # refunded and revoked
        self.post(apple_notification(self.chain, "REFUND", {**renewed, "revocationDate": 1}))
        cache.clear()
        self.assertEqual(entitlements_for(self.user).tier, "free")
        self.assertEqual(StorePurchase.objects.get(transaction_id="71").refund_status, "refunded")


@override_settings(**IAP_SETTINGS)
class GoogleNotificationTests(StoreTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch(
            "google.oauth2.id_token.verify_oauth2_token",
            return_value={"email": "rtdn@bondah.iam.gserviceaccount.com", "email_verified": True},
        )
        self.verify_token = patcher.start()
        self.addCleanup(patcher.stop)

    def push(self, data, message_id=None, auth="Bearer good-token"):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("google-notifications"), pubsub_envelope(data, message_id),
                format="json", HTTP_AUTHORIZATION=auth,
            )

    def rtdn(self, **body):
        return {"version": "1.0", "packageName": PACKAGE, "eventTimeMillis": "1", **body}

    def test_unauthenticated_push_is_refused(self):
        self.assertEqual(self.push(self.rtdn(testNotification={}), auth="").status_code, 401)
        self.verify_token.side_effect = ValueError("bad token")
        self.assertEqual(self.push(self.rtdn(testNotification={})).status_code, 401)
        self.verify_token.side_effect = None
        self.verify_token.return_value = {"email": "someone@else.com", "email_verified": True}
        self.assertEqual(self.push(self.rtdn(testNotification={})).status_code, 401)
        self.assertFalse(StoreNotification.objects.exists())

    @override_settings(GOOGLE_RTDN_AUDIENCE="")
    def test_refuses_everything_when_not_configured(self):
        self.assertEqual(self.push(self.rtdn(testNotification={})).status_code, 401)

    def test_other_package_is_acknowledged_and_dropped(self):
        response = self.push({**self.rtdn(testNotification={}), "packageName": "com.other"})
        self.assertEqual(response.status_code, 204)
        self.assertFalse(StoreNotification.objects.exists())

    def test_purchase_notification_credits_when_the_app_never_reported_it(self):
        self.play.products["tok-n"] = google_product(account_token=token_for(self.user))
        self.push(self.rtdn(oneTimeProductNotification={
            "version": "1.0", "notificationType": 1, "purchaseToken": "tok-n", "sku": "bondah_coins_30",
        }))
        self.assertEqual(balance(self.user), 30)
        self.assertEqual(StoreNotification.objects.get().status, "processed")
        # The app syncs later: nothing more is credited.
        self.assertEqual(self.verify_google("bondah_coins_30", "tok-n").data["status"], "already_processed")
        self.assertEqual(balance(self.user), 30)

    def test_voided_purchase_claws_back_once(self):
        self.play.products["tok-v"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-v")
        wallet_service.debit(self.user, 4, kind="gift_sent", idempotency_key="spend")
        voided = self.rtdn(voidedPurchaseNotification={
            "purchaseToken": "tok-v", "orderId": "GPA.3301-1111-2222-33333", "productType": 2, "refundType": 1,
        })
        self.push(voided, message_id="m1")
        self.push(voided, message_id="m1")  # redelivery
        self.push(voided, message_id="m2")  # same refund, new message
        wallet = Wallet.objects.get(user=self.user)
        self.assertEqual((wallet.available_balance, wallet.coin_debt), (0, 4))
        self.assertEqual(StoreNotification.objects.count(), 2)
        self.assertEqual(WalletTransaction.objects.filter(payment_method="store_refund").count(), 1)

    def test_daily_sweep_applies_missed_refunds(self):
        from dating.tasks import sweep_google_voided_purchases

        self.play.products["tok-s"] = google_product(account_token=token_for(self.user))
        self.verify_google("bondah_coins_10", "tok-s")
        self.play.voided = [{"purchaseToken": "tok-s", "orderId": "GPA.3301-1111-2222-33333",
                             "voidedTimeMillis": "1"}]
        self.assertEqual(sweep_google_voided_purchases(), "applied 1 voided purchases")
        self.assertEqual(sweep_google_voided_purchases(), "applied 1 voided purchases")  # no double take
        self.assertEqual(balance(self.user), 0)
        self.assertEqual(WalletTransaction.objects.filter(payment_method="store_refund").count(), 1)

    def test_subscription_upgrade_replaces_old_plan_and_acknowledges(self):
        token = token_for(self.user)
        self.play.subscriptions["sub-pro"] = google_subscription(account_token=token)
        response = self.verify_google("bondah_pro_monthly", "sub-pro")
        self.assertEqual(response.data["status"], "subscription_active")
        self.assertEqual(self.play.acknowledged, ["sub-pro"])
        self.assertEqual(entitlements_for(self.user).tier, "pro")

        self.play.subscriptions["sub-prime"] = google_subscription(
            product_id="bondah_prime_monthly", account_token=token, linked="sub-pro",
            order_id="GPA.3301-9999-0000-00001",
        )
        self.push(self.rtdn(subscriptionNotification={
            "version": "1.0", "notificationType": 4, "purchaseToken": "sub-prime",
            "subscriptionId": "bondah_prime_monthly",
        }))
        cache.clear()
        self.assertEqual(entitlements_for(self.user).tier, "prime")
        self.assertEqual(
            UserSubscription.objects.get(original_transaction_id="sub-pro").status, "expired"
        )

    def test_failed_notification_can_be_replayed(self):
        self.push(self.rtdn(oneTimeProductNotification={
            "version": "1.0", "notificationType": 1, "purchaseToken": "t", "sku": "bondah_coins_unknown",
        }))
        row = StoreNotification.objects.get()
        self.assertEqual(row.status, "failed")
        self.assertIn("Unknown coin product", row.error)

    def test_store_outage_is_retried_not_marked_failed(self):
        from dating.services.iap.notifications import process

        self.play.fail_with = StoreUnavailable("down")
        row = StoreNotification.objects.create(
            store="google", notification_id="x", notification_type="subscriptionNotification",
            payload=self.rtdn(subscriptionNotification={"purchaseToken": "a", "notificationType": 2}),
        )
        with self.assertRaises(StoreUnavailable):
            process(row.pk)
        row.refresh_from_db()
        self.assertEqual(row.status, "received")


@unittest.skipUnless(connection.vendor == "postgresql", "row locks need PostgreSQL")
@override_settings(**IAP_SETTINGS)
class ConcurrentCallbackTests(TransactionTestCase):
    """Two requests for the same purchase at the same moment credit it once."""

    def setUp(self):
        self.chain = FakeAppleChain()
        self.apple = FakeAppleAPI(self.chain)
        patcher = self.apple.patch()
        patcher.start()
        self.addCleanup(patcher.stop)
        BondcoinPackage.objects.get_or_create(
            apple_product_id="bondah_coins_20",
            defaults={"name": "20", "google_product_id": "bondah_coins_20",
                      "bondcoin_amount": 20, "price_usd": Decimal("60.00")},
        )

    def test_parallel_verifications_credit_once(self):
        user = make_user("race@example.com")
        self.apple.add(apple_transaction(account_token=token_for(user)))
        barrier = threading.Barrier(6)
        results, errors = [], []

        def run():
            try:
                barrier.wait()
                results.append(purchases.submit(user, platform="ios", product_id="",
                                                transaction_id="2000000111").status)
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=run) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(results.count("credited"), 1)
        self.assertEqual(results.count("already_processed"), 5)
        self.assertEqual(balance(user), 20)
        self.assertEqual(StorePurchase.objects.count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(payment_method="purchase").count(), 1)
