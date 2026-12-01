"""The Bondmaker Agreement: an approved bondmaker signs the current version
before bondmaker mode opens, and every bondmaker action is refused until then."""

from django.urls import reverse

from dating.models import BondmakerAgreementAcceptance, Post
from dating.services import onboarding_service
from dating.services.onboarding_service import BONDMAKER_AGREEMENT_VERSION

from .test_onboarding import Fixture, User, complete_seeker


class AgreementTests(Fixture):
    def setUp(self):
        super().setUp()
        self.bm = User.objects.create_user(email="bm@example.com", password="Passw0rd!", name="Kofi", is_matchmaker=True)
        # Test bondmakers sign automatically (see dating/tests/__init__.py); this one hasn't yet
        BondmakerAgreementAcceptance.objects.filter(user=self.bm).delete()
        onboarding_service.set_selected_role(self.bm, "bondmaker")

    def accept(self, version=BONDMAKER_AGREEMENT_VERSION, user=None):
        self.client.force_authenticate(user or self.bm)
        return self.client.post(
            reverse("bondmaker-agreement"),
            {"version": version},
            format="json",
            HTTP_USER_AGENT="okhttp/4.12.0",
            HTTP_X_FORWARDED_FOR="102.91.71.103, 10.0.0.1",
        )

    def test_approved_bondmaker_signs_before_bondmaker_mode_opens(self):
        s = self.state(self.bm)
        self.assertEqual(s["next"], "bondmaker_agreement")
        self.assertIsNone(s["active_mode"])
        self.assertEqual(s["bondmaker_agreement"], {"version": BONDMAKER_AGREEMENT_VERSION, "accepted": False})

        res = self.accept()
        self.assertEqual(res.status_code, 200)
        onboarding = res.json()["onboarding"]
        self.assertEqual((onboarding["next"], onboarding["active_mode"]), ("app", "bondmaker"))
        self.assertTrue(onboarding["bondmaker_agreement"]["accepted"])

        row = BondmakerAgreementAcceptance.objects.get(user=self.bm)
        self.assertEqual((row.version, row.ip_address, row.user_agent), (BONDMAKER_AGREEMENT_VERSION, "102.91.71.103", "okhttp/4.12.0"))

    def test_accepting_twice_keeps_one_record(self):
        self.accept()
        self.assertEqual(self.accept().status_code, 200)
        self.assertEqual(BondmakerAgreementAcceptance.objects.filter(user=self.bm).count(), 1)

    def test_an_old_version_is_refused(self):
        res = self.accept(version="2020-01-01")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()["code"], "agreement_outdated")
        self.assertFalse(onboarding_service.agreement_accepted(self.bm))

    def test_only_approved_bondmakers_sign(self):
        res = self.accept(user=self.user)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["code"], "not_a_bondmaker")

    def test_bondmaker_actions_are_refused_until_signed(self):
        self.client.force_authenticate(self.bm)
        for name, kwargs in (
            ("bondmaker-dashboard", {}),
            ("match-queue", {}),
        ):
            res = self.client.get(reverse(name, kwargs=kwargs))
            self.assertEqual(res.status_code, 403, name)
            self.assertEqual(res.json()["code"], "bondmaker_agreement_required", name)

        res = self.client.post(reverse("bondstory-posts-list"), {"content": "Hello"}, format="json")
        self.assertEqual(res.status_code, 403)
        self.assertEqual(Post.objects.count(), 0)

        self.accept()
        self.client.force_authenticate(self.bm)
        self.assertEqual(self.client.get(reverse("bondmaker-dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("match-queue")).status_code, 200)

    def test_seeker_mode_stays_open_without_signing(self):
        complete_seeker(self.bm)
        onboarding_service.set_selected_role(self.bm, "looking_for_love")
        s = self.state(self.bm)
        self.assertEqual((s["next"], s["active_mode"]), ("app", "love_seeker"))

    def test_a_new_agreement_version_asks_again(self):
        self.accept()
        BondmakerAgreementAcceptance.objects.filter(user=self.bm).update(version="2026-01-01")
        self.assertEqual(self.state(self.bm)["next"], "bondmaker_agreement")
