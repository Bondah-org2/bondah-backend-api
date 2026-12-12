"""
Distance in the database: the swipe deck's max_distance filter and the shared
distance_km_expression. latitude/longitude are DecimalFields, so the maths
must not mix decimals and floats (that raised FieldError and a 500 on Home).
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from dating.location_utils import distance_km_expression
from dating.models import Visibility

User = get_user_model()

TEST_OVERRIDES = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)

ACCRA = (Decimal("5.60370000"), Decimal("-0.18700000"))
ACCRA_NEARBY = (Decimal("5.61400000"), Decimal("-0.20500000"))  # about 2 km away
KUMASI = (Decimal("6.68850000"), Decimal("-1.62440000"))  # about 200 km away


def make_user(email, name, where=None, **extra):
    lat, lng = where or (None, None)
    return User.objects.create_user(
        email=email, password="Pass123!", name=name, country="Ghana", latitude=lat, longitude=lng, **extra
    )


class DistanceExpressionTests(TestCase):
    def test_distances_are_computed_for_decimal_coordinates(self):
        make_user("near@example.com", "Near", ACCRA_NEARBY)
        make_user("far@example.com", "Far", KUMASI)
        rows = dict(
            User.objects.annotate(d=distance_km_expression(*ACCRA)).values_list("name", "d")
        )
        self.assertAlmostEqual(rows["Near"], 2.3, delta=0.5)
        self.assertAlmostEqual(rows["Far"], 200, delta=10)

    def test_same_spot_is_zero_not_an_error(self):
        # Rounding can push the cosine past 1 here; it is clamped
        make_user("same@example.com", "Same", ACCRA)
        distance = User.objects.annotate(d=distance_km_expression(*ACCRA)).get(name="Same").d
        self.assertAlmostEqual(distance, 0, delta=0.01)

    def test_rows_without_a_location_get_no_distance(self):
        make_user("nowhere@example.com", "Nowhere")
        distance = User.objects.annotate(d=distance_km_expression(*ACCRA)).get(name="Nowhere").d
        self.assertIsNone(distance)


@override_settings(**TEST_OVERRIDES)
class SwipeDeckDistanceTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("me@example.com", "Me", ACCRA)
        bondmaker = make_user("bm@example.com", "Bondmaker", is_matchmaker=True)
        for email, where in (("near@example.com", ACCRA_NEARBY), ("far@example.com", KUMASI)):
            person = make_user(email, email, where)
            Visibility.objects.create(
                owner=person, bondmaker=bondmaker, visibility="public",
                status="approved", expires_at=timezone.now() + timedelta(days=30),
            )
        self.client.force_authenticate(user=self.user)

    def test_max_distance_keeps_people_nearby(self):
        response = self.client.get(reverse("user-swipe-deck"), {"max_distance": 50})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([r["name"] for r in response.data["results"]], ["near@example.com"])

    def test_card_carries_the_full_profile(self):
        # The card's photo story and the full profile sheet read these
        response = self.client.get(reverse("user-swipe-deck"), {"max_distance": 50})
        card = response.data["results"][0]
        for key in ("profile_gallery", "dating_type", "job_title", "city", "country", "is_verified"):
            self.assertIn(key, card)
        self.assertFalse(card["is_verified"])
        self.assertIn("username", card["bondmaker"])

    def test_wider_distance_includes_both_nearest_first(self):
        response = self.client.get(reverse("user-swipe-deck"), {"max_distance": 500})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [r["name"] for r in response.data["results"]], ["near@example.com", "far@example.com"]
        )


@override_settings(**TEST_OVERRIDES)
class SwipeDeckAgeTests(APITestCase):
    """min_age / max_age run in the database, so every page is already filtered."""

    def setUp(self):
        cache.clear()
        self.user = make_user("me@example.com", "Me", ACCRA)
        bondmaker = make_user("bm@example.com", "Bondmaker", is_matchmaker=True)
        today = timezone.localdate()

        def born(years, days=0):
            return today.replace(year=today.year - years) - timedelta(days=days)

        people = {
            "twenty": born(20),
            "turns28today": born(28),
            "almost28": born(28) + timedelta(days=1),  # still 27
            "forty": born(40),
            "nobirthday": None,
        }
        for name, dob in people.items():
            person = make_user(f"{name}@example.com", name, ACCRA_NEARBY, date_of_birth=dob)
            Visibility.objects.create(
                owner=person, bondmaker=bondmaker, visibility="public",
                status="approved", expires_at=timezone.now() + timedelta(days=30),
            )
        self.client.force_authenticate(user=self.user)

    def names(self, **params):
        response = self.client.get(reverse("user-swipe-deck"), params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return sorted(r["name"] for r in response.data["results"])

    def test_no_age_filter_shows_everyone(self):
        self.assertEqual(
            self.names(), ["almost28", "forty", "nobirthday", "turns28today", "twenty"]
        )

    def test_range_is_inclusive_on_birthdays(self):
        self.assertEqual(self.names(min_age=18, max_age=27), ["almost28", "twenty"])
        self.assertEqual(self.names(min_age=28, max_age=37), ["turns28today"])

    def test_open_ended_upper_band(self):
        self.assertEqual(self.names(min_age=38), ["forty"])

    def test_bad_numbers_are_ignored_not_a_500(self):
        response = self.client.get(
            reverse("user-swipe-deck"), {"min_age": "abc", "max_distance": "far"}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 5)

    def test_card_carries_looking_for(self):
        User.objects.filter(name="twenty").update(looking_for="Someone kind")
        response = self.client.get(reverse("user-swipe-deck"), {"min_age": 18, "max_age": 27})
        by_name = {r["name"]: r for r in response.data["results"]}
        self.assertEqual(by_name["twenty"]["looking_for"], "Someone kind")
