from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from core.models import Application, AuditLog, Invitation, Project, RequestStatus, Team, TeamMember, User
from core.services import InvitationAlreadyProcessed, transition_request


class TeamCapacityTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create(username="owner")
        self.applicant = User.objects.create(username="applicant")
        self.invitee = User.objects.create(username="invitee")
        self.project = Project.objects.create(
            owner=self.owner, title="Capacity", project_type=Project.Type.COURSE, max_members=2
        )
        self.team = Team.objects.create(project=self.project, leader=self.owner)
        TeamMember.objects.create(team=self.team, user=self.owner)
        self.application = Application.objects.create(project=self.project, applicant=self.applicant)
        self.invitation = Invitation.objects.create(team=self.team, inviter=self.owner, invitee=self.invitee)

    def test_stale_request_cannot_be_processed_twice(self):
        stale = Invitation.objects.get(pk=self.invitation.pk)
        transition_request(self.invitation, "accept", self.invitee)
        with self.assertRaises(InvitationAlreadyProcessed):
            transition_request(stale, "reject", self.invitee)
        self.invitation.refresh_from_db()
        self.assertEqual(self.invitation.status, RequestStatus.ACCEPTED)
        self.assertEqual(AuditLog.objects.filter(target_type="Invitation").count(), 1)

    def test_full_team_leaves_other_request_pending(self):
        transition_request(self.application, "accept", self.owner)
        with self.assertRaisesMessage(ValidationError, "团队人数已满"):
            transition_request(self.invitation, "accept", self.invitee)
        self.invitation.refresh_from_db()
        self.assertEqual(self.invitation.status, RequestStatus.PENDING)
        self.assertEqual(self.team.members.count(), 2)

    def test_application_and_invitation_compete_for_last_slot(self):
        if connection.vendor == "sqlite" and connection.creation.is_in_memory_db(
            connection.settings_dict["NAME"]
        ):
            self.skipTest("Run with a file-backed SQLite test database or MySQL.")
        start = Barrier(2, timeout=10)

        def accept(model, request_id, actor):
            try:
                request = model.objects.get(pk=request_id)
                start.wait()
                transition_request(request, "accept", actor)
                return "accepted"
            except ValidationError as error:
                return str(error.detail[0])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            application = pool.submit(accept, Application, self.application.pk, self.owner)
            invitation = pool.submit(accept, Invitation, self.invitation.pk, self.invitee)
            self.assertCountEqual([application.result(), invitation.result()], ["accepted", "团队人数已满"])

        self.application.refresh_from_db()
        self.invitation.refresh_from_db()
        self.assertCountEqual(
            [self.application.status, self.invitation.status],
            [RequestStatus.ACCEPTED, RequestStatus.PENDING],
        )
        self.assertEqual(self.team.members.count(), 2)
    def test_application_and_invitation_api_compete_for_last_slot(self):
        """The idempotent invitation endpoint keeps the shared capacity lock."""
        if connection.vendor == "sqlite" and connection.creation.is_in_memory_db(
            connection.settings_dict["NAME"]
        ):
            self.skipTest("Run with a file-backed SQLite test database or MySQL.")

        start = Barrier(2, timeout=10)
        invitee_token = Token.objects.create(user=self.invitee)

        def accept_application():
            try:
                request = Application.objects.get(pk=self.application.pk)
                start.wait()
                transition_request(request, "accept", self.owner)
                return "accepted"
            except ValidationError as error:
                return str(error.detail[0])
            finally:
                connections.close_all()

        def accept_invitation_via_api():
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Token {invitee_token.key}")
                start.wait()
                response = client.post(
                    f"/api/v1/invitations/{self.invitation.pk}/transition",
                    {"action": "accept"},
                    format="json",
                )
                if response.status_code == 200:
                    return "accepted"
                return str(response.data["details"][0])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            application = pool.submit(accept_application)
            invitation = pool.submit(accept_invitation_via_api)
            self.assertCountEqual(
                [application.result(), invitation.result()],
                ["accepted", "团队人数已满"],
            )

        self.application.refresh_from_db()
        self.invitation.refresh_from_db()
        self.assertCountEqual(
            [self.application.status, self.invitation.status],
            [RequestStatus.ACCEPTED, RequestStatus.PENDING],
        )
        self.assertEqual(self.team.members.count(), 2)

