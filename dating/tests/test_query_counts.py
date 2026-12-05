"""Lists must cost the same number of queries however many rows they show."""

from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from dating.models import (
    DocumentVerification,
    LiveJoinRequest,
    LiveSession,
    LivenessVerification,
    Specialisation,
    UserRoleSelection,
)

from .base import TEST_OVERRIDES

User = get_user_model()


@override_settings(**TEST_OVERRIDES)
class ListQueryCountTests(APITestCase):
    def setUp(self):
        self.user = self._user("viewer")
        self.client.force_authenticate(self.user)
        self.skill = Specialisation.objects.first() or Specialisation.objects.create(category="dating")
        self.made = 0

    def _user(self, name):
        return User.objects.create_user(email=f"{name}@example.com", password="Pass123!", name=name)

    def _queries(self, url):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.content[:300])
        return len(captured), response.json()

    def _assert_flat(self, url, add_row, rows):
        add_row()
        self._queries(url)  # first call may create or cache things
        few, body = self._queries(url)
        self.assertEqual(len(rows(body)), 1)
        for _ in range(3):
            add_row()
        many, body = self._queries(url)
        self.assertEqual(len(rows(body)), 4)
        self.assertEqual(few, many)

    def _next(self):
        self.made += 1
        return self.made

    @staticmethod
    def _results(body):
        return body["results"] if isinstance(body, dict) else body

    def test_explore(self):
        def add():
            person = self._user(f"p{self._next()}")
            person.specialisations.add(self.skill)
            UserRoleSelection.objects.create(user=person, selected_role="looking_for_love")

        self._assert_flat("/api/v1/users/explore/", add, self._results)

    def test_document_verifications(self):
        self._assert_flat(
            "/api/v1/document-verification/",
            lambda: DocumentVerification.objects.create(
                user=self.user, document_type="passport", front_image_url="https://example.com/a.jpg"
            ),
            self._results,
        )

    def test_live_join_requests(self):
        def add():
            session = LiveSession.objects.create(user=self._user(f"h{self._next()}"), title="Live")
            LiveJoinRequest.objects.create(session=session, requester=self.user)

        self._assert_flat("/api/v1/live-sessions/join-requests/", add, self._results)

    def test_recent_liveness_checks(self):
        self._assert_flat(
            "/api/v1/liveness/verification/status/",
            lambda: LivenessVerification.objects.create(user=self.user, session_id=f"s{self._next()}"),
            lambda body: body["recent_liveness_checks"],
        )
