"""The suggestion engine behind Explore more profile: every love tap counts as
love (sent or not), the engine learns the seeker's taste from loves and
passes, and suggestions rank by it."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from dating.models import LoveSignal, TasteProfile, Visibility
from dating.services import taste_engine, wallet_service

User = get_user_model()

TEST_OVERRIDES = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)


def born(years_ago):
    today = date.today()
    return today.replace(year=today.year - years_ago) - timedelta(days=10)


class Base(APITestCase):
    n = 0

    def setUp(self):
        cache.clear()
        self.bm = User.objects.create_user(
            email="bm@example.com", password="x", name="Esi", is_matchmaker=True, country="Ghana"
        )
        self.me = self.person("me", gender="female", preferred_gender="male", age=28)

    def person(self, name, visible=True, age=30, **fields):
        Base.n += 1
        user = User.objects.create_user(
            email=f"{name}{Base.n}@example.com", password="x", name=name,
            country=fields.pop("country", "Ghana"), date_of_birth=born(age), **fields,
        )
        if visible:
            Visibility.objects.create(
                owner=user, bondmaker=self.bm, visibility="public", status="approved",
                expires_at=timezone.now() + timedelta(days=10),
            )
        return user

    def tap(self, target, kind="like", user=None):
        self.client.force_authenticate(user=user or self.me)
        return self.client.post(
            reverse("user-interaction"), {"target_user": target.id, "interaction_type": kind}, format="json"
        )


@override_settings(**TEST_OVERRIDES)
class LoveTapTests(Base):
    def test_love_without_coins_still_counts_as_love(self):
        kofi = self.person("Kofi", gender="male")
        response = self.tap(kofi)
        self.assertEqual(response.status_code, 402)

        signal = LoveSignal.objects.get(seeker=self.me, target=kofi)
        self.assertEqual((signal.kind, signal.outcome), ("love", "insufficient_coins"))
        self.assertIn("gender:male", signal.features)

    def test_love_to_someone_no_longer_visible_still_counts(self):
        kofi = self.person("Kofi", gender="male", visible=False)
        self.assertEqual(self.tap(kofi).status_code, 400)
        self.assertEqual(LoveSignal.objects.get(seeker=self.me, target=kofi).outcome, "not_visible")

    def test_sent_love_and_pass(self):
        wallet_service.credit(self.me, 5, kind="purchase", idempotency_key="seed")
        kofi = self.person("Kofi", gender="male")
        yaw = self.person("Yaw", gender="male")
        self.assertEqual(self.tap(kofi).status_code, 201)
        self.assertEqual(self.tap(yaw, "pass").status_code, 201)

        self.assertEqual(LoveSignal.objects.get(target=kofi).outcome, "sent")
        self.assertEqual(LoveSignal.objects.get(target=yaw).kind, "pass")

    def test_love_stays_love_after_a_later_pass_and_repeat_taps_add_up(self):
        kofi = self.person("Kofi", gender="male")
        self.tap(kofi)
        self.tap(kofi)
        self.tap(kofi, "pass")
        signal = LoveSignal.objects.get(seeker=self.me, target=kofi)
        self.assertEqual(signal.kind, "love")
        self.assertEqual(signal.taps, 2)

    def test_undone_pass_is_forgotten_undone_love_is_kept(self):
        kofi = self.person("Kofi", gender="male")
        yaw = self.person("Yaw", gender="male")
        taste_engine.record(self.me, kofi, "love", "sent")
        taste_engine.record(self.me, yaw, "pass", "passed")

        taste_engine.undo(self.me, kofi.id, "like")
        taste_engine.undo(self.me, yaw.id, "pass")

        self.assertEqual(LoveSignal.objects.get(target=kofi).outcome, "undone")
        self.assertFalse(LoveSignal.objects.filter(target=yaw).exists())

    def test_bondmakers_are_not_learned_from(self):
        taste_engine.record(self.bm, self.me, "love", "sent")
        taste_engine.record(self.me, self.bm, "love", "sent")
        self.assertFalse(LoveSignal.objects.exists())


class LearningTests(APITestCase):
    def test_loved_features_weigh_more_than_passed_ones(self):
        now = timezone.now()
        rows = [("love", ["goal:marriage", "trait:kind"], now)] * 6 + [
            ("pass", ["goal:casual", "trait:kind"], now)
        ] * 6
        weights, confidence, _, loves, passes = taste_engine.learn(rows, now)
        self.assertGreater(weights["goal:marriage"], 0.5)
        self.assertLess(weights["goal:casual"], -0.5)
        self.assertGreater(weights["goal:marriage"], weights["trait:kind"])
        self.assertEqual((loves, passes), (6, 6))
        self.assertAlmostEqual(confidence, 12 / taste_engine.CONFIDENT_AT)

    def test_only_loves_still_teaches(self):
        now = timezone.now()
        rows = [("love", ["hobby:hiking"], now)] * 5 + [("love", ["hobby:chess"], now)]
        weights, *_ = taste_engine.learn(rows, now)
        self.assertGreater(weights["hobby:hiking"], weights["hobby:chess"])

    def test_old_signals_count_less(self):
        now = timezone.now()
        old = now - timedelta(days=180)
        rows = [("love", ["goal:casual"], old)] * 4 + [("love", ["goal:marriage"], now)] * 4
        weights, *_ = taste_engine.learn(rows, now)
        self.assertGreater(weights["goal:marriage"], weights["goal:casual"])

    def test_no_loves_no_weights(self):
        weights, confidence, *_ = taste_engine.learn([("pass", ["goal:casual"], timezone.now())])
        self.assertEqual((weights, confidence), ({}, 0.0))


@override_settings(**TEST_OVERRIDES)
class SuggestionTests(Base):
    def suggestions(self, user=None):
        self.client.force_authenticate(user=user or self.me)
        return self.client.get(reverse("recommended-profiles")).data["results"]

    def test_my_type_rises_after_loving_people_like_them(self):
        # Shown earlier only because they were active more recently.
        plain = self.person("Plain", gender="male", dating_type="casual")
        plain.last_seen = timezone.now()
        plain.save(update_fields=["last_seen"])
        my_type = self.person("Type", gender="male", hobbies=["hiking"], traits=["Calm"])
        self.assertEqual([r["id"] for r in self.suggestions()], [plain.id, my_type.id])

        # Loves that never went out (no coins) and passes teach the engine.
        for i in range(8):
            loved = self.person(f"L{i}", gender="male", hobbies=["hiking"], traits=["Calm"])
            self.assertEqual(self.tap(loved).status_code, 402)
            passed = self.person(f"P{i}", gender="male", dating_type="casual", visible=False)
            taste_engine.record(self.me, passed, "pass", "passed")

        rows = self.suggestions()
        ids = [r["id"] for r in rows]
        self.assertLess(ids.index(my_type.id), ids.index(plain.id))
        self.assertIn("your_type", rows[ids.index(my_type.id)]["reasons"])
        self.assertTrue(TasteProfile.objects.get(user=self.me).weights)

    def test_loved_by_seekers_with_the_same_taste(self):
        shared = self.person("Shared", gender="male", visible=False)
        favourite = self.person("Fav", gender="male")
        other = self.person("Other", gender="male")
        other.last_seen = timezone.now()
        other.save(update_fields=["last_seen"])
        twin = self.person("Twin", gender="female")
        taste_engine.record(self.me, shared, "love", "sent")
        taste_engine.record(twin, shared, "love", "sent")
        taste_engine.record(twin, favourite, "love", "sent")

        rows = self.suggestions()
        self.assertEqual(rows[0]["id"], favourite.id)
        self.assertIn("loved_by_similar", rows[0]["reasons"])

    def test_query_count_does_not_grow_with_the_pool(self):
        for i in range(3):
            self.person(f"A{i}", gender="male", hobbies=["x"])
        taste_engine.record(self.me, self.person("S", gender="male"), "love", "sent")
        self.suggestions()  # warm up (rebuilds the taste profile once)
        with CaptureQueriesContext(connection) as small:
            self.suggestions()
        for i in range(12):
            other = self.person(f"B{i}", gender="male", hobbies=["y"], traits=["Calm"])
            TasteProfile.objects.create(user=other, weights={"gender:female": 1}, confidence=1)
        with CaptureQueriesContext(connection) as big:
            self.suggestions()
        self.assertEqual(len(small), len(big))
