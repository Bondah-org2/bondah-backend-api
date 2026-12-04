from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from dating.models import DocumentVerification

User = get_user_model()


class BondmakerLinkTests(APITestCase):
    def setUp(self):
        self.seeker = User.objects.create_user(email="s@example.com", password="Pass123!", name="Ama")
        self.bm = self.bondmaker("Esi_Bonds", "bm@example.com")
        for _ in range(2):
            DocumentVerification.objects.create(
                user=self.bm, document_type="passport", status="approved", is_authentic=True
            )

    def bondmaker(self, username, email):
        return User.objects.create_user(
            email=email, password="Pass123!", name="Esi", username=username, is_matchmaker=True
        )

    def get(self, username, user=None):
        self.client.force_authenticate(user or self.seeker)
        return self.client.get(reverse("bondmaker-by-username", args=[username]))

    def test_opens_the_profile_in_any_letter_case(self):
        for username in ("Esi_Bonds", "esi_bonds"):
            res = self.get(username)
            self.assertEqual(res.status_code, 200)
            self.assertEqual((res.json()["id"], res.json()["verified"]), (self.bm.id, True))
            self.assertNotIn("email", res.json())

    def test_a_bondmaker_can_open_their_own_link(self):
        self.assertEqual(self.get("Esi_Bonds", self.bm).status_code, 200)

    def test_unknown_unverified_and_seekers_are_not_found(self):
        self.bondmaker("unverified", "u@example.com")
        User.objects.filter(pk=self.seeker.pk).update(username="seeker1")
        for username in ("nobody", "unverified", "seeker1"):
            self.assertEqual(self.get(username).status_code, 404, username)

    def test_signed_out_people_get_no_profile_data(self):
        self.assertEqual(self.client.get(reverse("bondmaker-by-username", args=["Esi_Bonds"])).status_code, 401)

    def test_the_page_opens_the_app_and_looks_nobody_up(self):
        with self.assertNumQueries(0):
            res = self.client.get("/bondmaker/Esi_Bonds")
        self.assertContains(res, 'href="bondah://bondmaker/Esi_Bonds"')
        self.assertEqual(self.client.get("/bondmaker/nobody_here/").status_code, 200)

    def test_odd_usernames_are_refused(self):
        for path in ("/bondmaker/a", "/bondmaker/%3Cscript%3E", "/bondmaker/x/../y"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
