"""
Tests for the gift catalog: the seeded gifts, the one-call catalog the app's
gift sheet reads, the bundled image fallback, catalog caching, and the
principal-admin catalog endpoints with gift_icon uploads.
"""

import importlib

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from dating.models import GiftCategory, GiftTransaction, MediaUpload, VirtualGift
from dating.serializers.wallet import _bundled_gift_icon
from dating.services import wallet_service
from dating.tests.test_media import PNG, TEST_OVERRIDES as MEDIA_OVERRIDES, MediaTestMixin

User = get_user_model()

TEST_OVERRIDES = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)

seed_migration = importlib.import_module("dating.migrations.0086_seed_gift_catalog")

SEEDED_SLUGS = [slug for gifts in seed_migration.GIFTS.values() for slug, _, _ in gifts]


def make_user(email, name, **extra):
    return User.objects.create_user(email=email, password="Pass123!", name=name, **extra)


@override_settings(**TEST_OVERRIDES)
class SeedTests(TestCase):
    def test_seed_creates_three_tabs_of_eight(self):
        names = list(GiftCategory.objects.order_by("sort_order").values_list("name", flat=True))
        self.assertEqual(names, ["charm", "treasure", "unique"])
        for category in GiftCategory.objects.all():
            self.assertEqual(category.gifts.filter(slug__isnull=False).count(), 8)
        self.assertEqual(VirtualGift.objects.filter(slug__in=SEEDED_SLUGS).count(), 24)
        self.assertEqual(VirtualGift.objects.get(slug="private-jet").cost_bondcoins, 200)

    def test_price_correction_keeps_admin_prices(self):
        VirtualGift.objects.filter(slug="crown").update(cost_bondcoins=90)
        VirtualGift.objects.filter(slug="ruby").update(cost_bondcoins=77)
        importlib.import_module("dating.migrations.0095_design_gift_prices").correct_prices(django_apps, None)
        self.assertEqual(VirtualGift.objects.get(slug="crown").cost_bondcoins, 50)
        self.assertEqual(VirtualGift.objects.get(slug="ruby").cost_bondcoins, 77)

    def test_rerun_keeps_admin_edits_and_adds_nothing(self):
        VirtualGift.objects.filter(slug="rose-charm").update(cost_bondcoins=99, is_active=False)
        seed_migration.seed(django_apps, None)
        rose = VirtualGift.objects.get(slug="rose-charm")
        self.assertEqual(rose.cost_bondcoins, 99)
        self.assertFalse(rose.is_active)
        self.assertEqual(VirtualGift.objects.count(), 24)

    def test_gift_made_before_slugs_is_adopted_not_duplicated(self):
        VirtualGift.objects.filter(slug="pearl").update(slug=None, cost_bondcoins=65)
        seed_migration.seed(django_apps, None)
        self.assertEqual(VirtualGift.objects.filter(name="Pearl").count(), 1)
        pearl = VirtualGift.objects.get(name="Pearl")
        self.assertEqual(pearl.slug, "pearl")
        self.assertEqual(pearl.cost_bondcoins, 65)


@override_settings(**TEST_OVERRIDES)
class CatalogTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("viewer@example.com", "Viewer")
        self.client.force_authenticate(user=self.user)

    def get_catalog(self):
        return self.client.get(reverse("gift-catalog"))

    def test_requires_login(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.get_catalog().status_code, status.HTTP_401_UNAUTHORIZED)

    def test_tabs_and_gifts_in_display_order(self):
        response = self.get_catalog()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([tab["name"] for tab in response.data], ["charm", "treasure", "unique"])
        charm = [gift["slug"] for gift in response.data[0]["gifts"]]
        self.assertEqual(charm, [slug for slug, _, _ in seed_migration.GIFTS["charm"]])
        first = response.data[0]["gifts"][0]
        self.assertEqual(
            set(first), {"id", "slug", "name", "icon_url", "cost_bondcoins", "is_popular"}
        )

    def test_inactive_gifts_and_tabs_are_left_out(self):
        VirtualGift.objects.filter(slug="ruby").update(is_active=False)
        GiftCategory.objects.filter(name="unique").update(is_active=False)
        response = self.get_catalog()
        self.assertEqual([tab["name"] for tab in response.data], ["charm", "treasure"])
        treasure = [gift["slug"] for gift in response.data[1]["gifts"]]
        self.assertNotIn("ruby", treasure)
        self.assertEqual(len(treasure), 7)

    def test_bundled_image_used_until_one_is_uploaded(self):
        _bundled_gift_icon.cache_clear()
        gifts = {g["slug"]: g for tab in self.get_catalog().data for g in tab["gifts"]}
        self.assertTrue(gifts["rose-charm"]["icon_url"].endswith("/static/gifts/rose-charm.png"))
        self.assertTrue(gifts["rose-charm"]["icon_url"].startswith("http"))
        # No image designed into the backend yet: the app shows its placeholder
        self.assertIsNone(gifts["heart-charm"]["icon_url"])

    def test_query_count_does_not_grow_with_the_catalog(self):
        with CaptureQueriesContext(connection) as first:
            self.get_catalog()
        cache.clear()
        category = GiftCategory.objects.get(name="charm")
        for i in range(10):
            VirtualGift.objects.create(name=f"Extra {i}", category=category, cost_bondcoins=5)
        cache.clear()
        with CaptureQueriesContext(connection) as second:
            self.get_catalog()
        self.assertEqual(len(first), len(second))

    def test_cached_and_refreshed_when_a_gift_changes(self):
        self.get_catalog()
        with CaptureQueriesContext(connection) as cached:
            self.get_catalog()
        catalog_queries = [q for q in cached.captured_queries if "virtualgift" in q["sql"]]
        self.assertEqual(catalog_queries, [])

        gift = VirtualGift.objects.get(slug="crown")
        gift.cost_bondcoins = 95
        with self.captureOnCommitCallbacks(execute=True):
            gift.save()
        gifts = {g["slug"]: g for tab in self.get_catalog().data for g in tab["gifts"]}
        self.assertEqual(gifts["crown"]["cost_bondcoins"], 95)


@override_settings(**TEST_OVERRIDES)
class SendGiftCodeTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.sender = make_user("sender@example.com", "Sender")
        self.recipient = make_user("recipient@example.com", "Recipient")
        self.gift = VirtualGift.objects.get(slug="yacht")
        wallet_service.credit(self.sender, 50, kind="purchase", idempotency_key="seed")

    def test_short_balance_returns_code_and_charges_nothing(self):
        self.client.force_authenticate(user=self.sender)
        response = self.client.post(
            reverse("send-gift"),
            {"receiver_id": self.recipient.id, "gift_id": self.gift.id, "idempotency_key": "a" * 32},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "insufficient_coins")
        self.assertEqual(GiftTransaction.objects.count(), 0)

    def test_received_gift_shows_bundled_image(self):
        _bundled_gift_icon.cache_clear()
        wallet_service.credit(self.sender, 500, kind="purchase", idempotency_key="more")
        self.client.force_authenticate(user=self.sender)
        self.client.post(
            reverse("send-gift"),
            {"receiver_id": self.recipient.id, "gift_id": self.gift.id, "idempotency_key": "b" * 32},
            format="json",
        )
        self.client.force_authenticate(user=self.recipient)
        response = self.client.get(reverse("received-gifts"))
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        self.assertTrue(rows[0]["gift_icon"].endswith("/static/gifts/yacht.png"))


@override_settings(**MEDIA_OVERRIDES)
class AdminGiftTests(MediaTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.principal = make_user("principal@example.com", "Principal", is_staff=True)
        User.objects.filter(pk=self.principal.pk).update(is_principal_admin=True)
        self.principal.refresh_from_db()
        self.staff = make_user("staff@example.com", "Staff", is_staff=True)
        self.gift = VirtualGift.objects.get(slug="ruby")

    def detail_url(self, gift=None):
        return reverse("admin-gift-detail", kwargs={"pk": (gift or self.gift).pk})

    def test_only_the_principal_admin_gets_in(self):
        for user in (self.alice, self.staff):
            self.client.force_authenticate(user=user)
            self.assertEqual(self.client.get(reverse("admin-gifts")).status_code, 403)
            self.assertEqual(
                self.client.patch(self.detail_url(), {"cost_bondcoins": 1}, format="json").status_code,
                403,
            )
        self.gift.refresh_from_db()
        self.assertEqual(self.gift.cost_bondcoins, 30)

    def test_list_includes_inactive_gifts_and_send_counts(self):
        VirtualGift.objects.filter(slug="pearl").update(is_active=False)
        wallet_service.credit(self.alice, 200, kind="purchase", idempotency_key="seed")
        self.client.force_authenticate(user=self.alice)
        self.client.post(
            reverse("send-gift"),
            {"receiver_id": self.bob.id, "gift_id": self.gift.id, "idempotency_key": "c" * 32},
            format="json",
        )
        self.client.force_authenticate(user=self.principal)
        response = self.client.get(reverse("admin-gifts"))
        self.assertEqual(response.status_code, 200)
        rows = {row["slug"]: row for row in response.data}
        self.assertEqual(len(rows), 24)
        self.assertFalse(rows["pearl"]["is_active"])
        self.assertEqual(rows["ruby"]["times_sent"], 1)
        self.assertEqual(rows["crown"]["times_sent"], 0)

        categories = self.client.get(reverse("admin-gift-categories")).data
        self.assertEqual([c["name"] for c in categories], ["charm", "treasure", "unique"])

    def test_edit_price_order_and_availability(self):
        self.client.force_authenticate(user=self.principal)
        response = self.client.patch(
            self.detail_url(),
            {"cost_bondcoins": 75, "sort_order": 0, "is_active": False, "is_popular": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.gift.refresh_from_db()
        self.assertEqual(
            (self.gift.cost_bondcoins, self.gift.sort_order, self.gift.is_active, self.gift.is_popular),
            (75, 0, False, True),
        )

    def test_price_must_be_positive_and_slug_is_fixed(self):
        self.client.force_authenticate(user=self.principal)
        zero = self.client.patch(self.detail_url(), {"cost_bondcoins": 0}, format="json")
        self.assertEqual(zero.status_code, 400)
        self.client.patch(self.detail_url(), {"slug": "renamed"}, format="json")
        self.gift.refresh_from_db()
        self.assertEqual(self.gift.slug, "ruby")

    def test_delete_is_not_allowed(self):
        self.client.force_authenticate(user=self.principal)
        self.assertEqual(self.client.delete(self.detail_url()).status_code, 405)

    def test_create_a_new_gift(self):
        self.client.force_authenticate(user=self.principal)
        category = GiftCategory.objects.get(name="unique")
        response = self.client.post(
            reverse("admin-gifts"),
            {"name": "Star Necklace", "category": category.id, "cost_bondcoins": 150},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data["slug"])
        self.assertIsNone(response.data["image"])

    def test_gift_icon_upload_is_principal_only(self):
        denied = self.start_upload(self.alice, "gift_icon", "image/png", PNG)
        self.assertEqual(denied.status_code, 403)
        jpeg = self.start_upload(self.principal, "gift_icon", "image/jpeg", PNG)
        self.assertEqual(jpeg.status_code, 400)

    def test_uploaded_image_replaces_the_bundled_one(self):
        ref = self.upload(self.principal, "gift_icon", "image/png", PNG)
        self.client.force_authenticate(user=self.principal)
        response = self.client.patch(self.detail_url(), {"icon_url": ref}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.gift.refresh_from_db()
        self.assertEqual(self.gift.icon_url, ref)
        self.assertIsNotNone(MediaUpload.objects.get(object_key=ref[len("r2://"):]).attached_at)
        # Rendered as a signed link, not the raw reference
        self.assertTrue(response.json()["image"].startswith("https://r2.test/get/gifts/"))

    def test_other_purposes_and_raw_urls_are_rejected_as_images(self):
        photo = self.upload(self.principal, "profile_picture")
        self.client.force_authenticate(user=self.principal)
        for value in (photo, "https://example.com/ruby.png"):
            response = self.client.patch(self.detail_url(), {"icon_url": value}, format="json")
            self.assertEqual(response.status_code, 400)
        self.gift.refresh_from_db()
        self.assertIsNone(self.gift.icon_url)

    def test_removing_the_admin_keeps_the_gift_image(self):
        ref = self.upload(self.principal, "gift_icon", "image/png", PNG)
        self.client.force_authenticate(user=self.principal)
        self.client.patch(self.detail_url(), {"icon_url": ref}, format="json")
        key = ref[len("r2://"):]
        with self.captureOnCommitCallbacks(execute=True):
            self.principal.delete()
        self.assertNotIn(key, self.r2.deleted)
