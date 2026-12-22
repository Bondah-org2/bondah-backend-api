from django.test import TestCase, override_settings
from django.urls import reverse


class AppLinkFileTests(TestCase):
    @override_settings(ANDROID_APP_PACKAGE="com.bondah.match", ANDROID_APP_SHA256=["AA:BB", "CC:DD"])
    def test_android_asset_links_list_the_app_and_every_key(self):
        res = self.client.get("/.well-known/assetlinks.json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "application/json")
        target = res.json()[0]["target"]
        self.assertEqual(target["package_name"], "com.bondah.match")
        self.assertEqual(target["sha256_cert_fingerprints"], ["AA:BB", "CC:DD"])
        self.assertEqual(res.json()[0]["relation"], ["delegate_permission/common.handle_all_urls"])

    @override_settings(APPLE_TEAM_ID="")
    def test_no_ios_file_without_a_team_id(self):
        self.assertEqual(self.client.get(reverse("apple-app-site-association")).status_code, 404)

    @override_settings(APPLE_TEAM_ID="ABCDE12345", IOS_BUNDLE_ID="com.bondah.match")
    def test_ios_file_covers_bondmaker_links_only(self):
        res = self.client.get("/.well-known/apple-app-site-association")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "application/json")
        detail = res.json()["applinks"]["details"][0]
        self.assertEqual(detail["appIDs"], ["ABCDE12345.com.bondah.match"])
        self.assertEqual(detail["paths"], ["/bondmaker/*"])

    def test_files_are_read_only(self):
        self.assertEqual(self.client.post("/.well-known/assetlinks.json").status_code, 405)
