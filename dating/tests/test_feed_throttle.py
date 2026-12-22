"""Bond Story writes are rate limited per user, so a script cannot flood comments or likes."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test.utils import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from dating.models import Post

from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class FeedWriteThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.author = User.objects.create_user(
            email="bm@example.com", password="Pass123!", name="Esi", is_matchmaker=True
        )
        self.seeker = User.objects.create_user(email="ama@example.com", password="Pass123!", name="Ama")
        self.post = Post.objects.create(author=self.author, content="Hello", visibility="everyone")
        self.client.force_authenticate(self.seeker)

    def tearDown(self):
        cache.clear()

    def test_comment_flood_is_stopped(self):
        url = reverse("post-comments-list", kwargs={"post_pk": self.post.pk})
        codes = [self.client.post(url, {"content": f"nice {i}"}, format="json").status_code for i in range(61)]
        self.assertEqual(codes[:60], [201] * 60)
        self.assertEqual(codes[60], 429)

    def test_like_toggling_is_limited_but_reading_is_not(self):
        url = reverse("bondstory-posts-interact", kwargs={"pk": self.post.pk})
        codes = [self.client.post(url, {"interaction_type": "like"}).status_code for _ in range(61)]
        self.assertNotIn(429, codes[:60])
        self.assertEqual(codes[60], 429)
        self.assertEqual(self.client.get(reverse("bondstory-posts-list")).status_code, 200)


@override_settings(**TEST_OVERRIDES)
class SignedOutFeedTests(APITestCase):
    def test_signed_out_read_is_401_not_500(self):
        self.assertEqual(self.client.get("/api/v1/bondstory/posts/").status_code, 401)
