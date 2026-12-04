"""
Small copies and blurs of photos, and Bond Story views.
"""

import io

from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APITestCase

from dating.models import BondmakerSubscription, MediaUpload, Post, PostView, UserVerificationStatus
from dating.services import blurhash, media_previews
from dating.tasks import make_media_preview, purge_deleted_media

from .test_media import TEST_OVERRIDES, MediaTestMixin, make_user


def photo(width=2000, height=1500, color=(200, 80, 40), orientation=None):
    image = Image.new("RGB", (width, height), color)
    out = io.BytesIO()
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


class RenderTests(APITestCase):
    def test_blurhash_of_a_flat_color(self):
        # White has no detail: the average color is ffffff and every other part is 0
        code = blurhash.encode(b"\xff" * (8 * 8 * 3), 8, 8)
        self.assertEqual(len(code), 28)
        self.assertEqual(code[0], "L")
        value = 0
        for char in code[2:6]:
            value = value * 83 + blurhash.ALPHABET.index(char)
        self.assertEqual(value, 0xFFFFFF)

    def test_size_and_orientation(self):
        made = media_previews.render(photo(2000, 1000, orientation=6), 1280)
        # Turned a quarter: stored wide, seen tall
        self.assertEqual((made["width"], made["height"]), (1000, 2000))
        small = Image.open(io.BytesIO(made["data"]))
        self.assertEqual((small.format, small.size), ("WEBP", (640, 1280)))

    def test_small_photos_are_not_enlarged(self):
        made = media_previews.render(photo(300, 200), 1280)
        self.assertEqual(Image.open(io.BytesIO(made["data"])).size, (300, 200))


@override_settings(**TEST_OVERRIDES)
class PreviewTests(MediaTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.author = make_user("author@example.com", "Author", is_matchmaker=True)

    def upload_photo(self, purpose="post_image", data=None, owner=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.upload(owner or self.author, purpose, data=data or photo())

    def feed(self, user=None):
        self.client.force_authenticate(user=user or self.alice)
        response = self.client.get(reverse("bondstory-posts-list"))
        self.assertEqual(response.status_code, 200)
        return response.json()["results"]

    def test_feed_has_signed_previews_in_order(self):
        good, broken = self.upload_photo(), self.upload_photo(data=b"\xff\xd8\xff\xe0" + b"\x00" * 60)
        self.author.bondmaker_profile_picture = self.upload_photo("bondmaker_profile_picture")
        self.author.save()
        Post.objects.create(
            author=self.author, content="Hi", image_urls=["https://old.example/a.jpg", good, broken]
        )
        post = self.feed()[0]
        legacy, preview, unreadable = post["image_previews"]
        self.assertIsNone(legacy)
        self.assertIsNone(unreadable)
        self.assertTrue(preview["url"].startswith("https://r2.test/get/"))
        self.assertIn("_preview.webp", preview["url"])
        self.assertEqual((preview["width"], preview["height"]), (2000, 1500))
        self.assertEqual(len(preview["blurhash"]), 28)
        self.assertIn("_preview.webp", post["author_card"]["profile_picture_preview"]["url"])
        # The original is still there for the full view
        self.assertTrue(post["image_urls"][1].endswith(".jpg?sig=1"))

    def test_feed_queries_do_not_grow_with_posts(self):
        def add():
            author = make_user(f"a{Post.objects.count()}@example.com", "A", is_matchmaker=True)
            Post.objects.create(author=author, content="x", image_urls=[self.upload_photo(owner=author)])

        add()
        with CaptureQueriesContext(connection) as one:
            self.feed()
        for _ in range(4):
            add()
        with CaptureQueriesContext(connection) as five:
            self.assertEqual(len(self.feed()), 5)
        self.assertEqual(len(one), len(five))

    def test_verified_badge(self):
        Post.objects.create(author=self.author, content="x")
        self.assertFalse(self.feed()[0]["author_card"]["verified"])
        UserVerificationStatus.objects.update_or_create(user=self.author, defaults={"verified_badge": True})
        self.assertTrue(self.feed()[0]["author_card"]["verified"])

    def test_preview_is_removed_with_the_photo(self):
        ref = self.upload_photo()
        upload = MediaUpload.objects.get(object_key=ref[5:])
        self.assertIn(upload.preview_key, self.r2.objects)
        MediaUpload.objects.filter(pk=upload.pk).update(status="deleted")
        purge_deleted_media()
        self.assertEqual(self.r2.objects, {})

    def test_private_documents_get_no_preview(self):
        ref = self.upload_photo("id_document")
        self.assertEqual(MediaUpload.objects.get(object_key=ref[5:]).preview_key, "")

    def test_command_fills_in_old_photos_once(self):
        ref = self.upload(self.author, "post_image", data=photo())  # commit hooks don't run here
        upload = MediaUpload.objects.get(object_key=ref[5:])
        self.assertEqual(upload.preview_key, "")
        call_command("make_media_previews", stdout=io.StringIO())
        upload.refresh_from_db()
        self.assertTrue(upload.preview_key)
        self.assertFalse(make_media_preview(str(upload.pk)))


@override_settings(**TEST_OVERRIDES)
class ViewCountTests(MediaTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.author = make_user("author@example.com", "Author", is_matchmaker=True)
        self.post = Post.objects.create(author=self.author, content="x")
        self.url = reverse("bondstory-posts-seen")

    def see(self, user, *ids):
        self.client.force_authenticate(user=user)
        return self.client.post(self.url, {"post_ids": ids}, format="json")

    def views(self, post=None):
        return Post.objects.get(pk=(post or self.post).pk).views_count

    def test_each_person_counts_once_and_the_author_never(self):
        self.assertEqual(self.see(self.alice, self.post.pk, self.post.pk).data, {"counted": 1})
        self.assertEqual(self.see(self.alice, self.post.pk).data, {"counted": 0})
        self.assertEqual(self.see(self.author, self.post.pk).data, {"counted": 0})
        self.see(self.bob, self.post.pk)
        self.assertEqual(self.views(), 2)
        self.assertEqual(PostView.objects.count(), 2)

    def test_posts_i_cannot_see_do_not_count(self):
        private = Post.objects.create(author=self.author, content="x", visibility="followers")
        self.assertEqual(self.see(self.alice, private.pk, 99999).data, {"counted": 0})
        BondmakerSubscription.objects.create(user=self.alice, bondmaker=self.author, active=True)
        self.assertEqual(self.see(self.alice, private.pk).data, {"counted": 1})

    def test_limits(self):
        self.assertEqual(self.see(self.alice).status_code, 400)
        self.assertEqual(self.see(self.alice, *range(1, 52)).status_code, 400)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.post(self.url, {"post_ids": [1]}, format="json").status_code, (401, 403))
