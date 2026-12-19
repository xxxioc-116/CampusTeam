from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import OperationalError, close_old_connections
from django.test import TestCase, TransactionTestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import (
    Application,
    AuditLog,
    Invitation,
    Project,
    RequestStatus,
    Team,
    TeamMember,
    User,
)
from core.views import InvitationTransitionView


class InvitationInboxApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.leader = User.objects.create_user(username="leader", role=User.Role.LEADER)
        cls.invitee = User.objects.create_user(username="invitee")
        cls.outsider = User.objects.create_user(username="outsider")
        cls.project = Project.objects.create(
            owner=cls.leader,
            title="邀请收件箱项目",
            description="测试",
            project_type=Project.Type.COURSE,
        )
        cls.team = Team.objects.create(project=cls.project, leader=cls.leader)
        TeamMember.objects.create(team=cls.team, user=cls.leader)
        cls.invitation = Invitation.objects.create(
            team=cls.team,
            inviter=cls.leader,
            invitee=cls.invitee,
            message="欢迎加入",
        )

    def setUp(self):
        self.client = APIClient()

    def auth(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def test_list_requires_authentication(self):
        self.assertEqual(self.client.get("/api/v1/invitations").status_code, 401)

    def test_list_returns_only_received_invitations_with_display_fields(self):
        self.auth(self.invitee)
        response = self.client.get("/api/v1/invitations")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["team_name"], "邀请收件箱项目")
        self.assertEqual(response.data[0]["inviter"]["username"], "leader")
        self.assertEqual(response.data[0]["message"], "欢迎加入")

        self.auth(self.outsider)
        self.assertEqual(self.client.get("/api/v1/invitations").data, [])

    def test_invitee_accepts_and_same_action_is_idempotent(self):
        self.auth(self.invitee)
        path = f"/api/v1/invitations/{self.invitation.id}/transition"
        accepted = self.client.post(path, {"action": "accept"}, format="json")
        self.assertEqual(accepted.status_code, 200)
        self.assertTrue(TeamMember.objects.filter(team=self.team, user=self.invitee).exists())
        repeated = self.client.post(path, {"action": "accept"}, format="json")
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data["status"], "accepted")
        self.assertEqual(TeamMember.objects.filter(team=self.team, user=self.invitee).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                action="invitation.accept",
                target_type="Invitation",
                target_id=str(self.invitation.id),
            ).count(),
            1,
        )

        conflicting = self.client.post(path, {"action": "reject"}, format="json")
        self.assertEqual(conflicting.status_code, 409)
        self.assertEqual(conflicting.data["code"], "invitation_already_processed")

    def test_accepting_old_invitation_after_application_fills_team_is_idempotent(self):
        """An existing member can accept an older invitation after the team becomes full."""
        self.project.max_members = 2
        self.project.save(update_fields=["max_members"])
        application = Application.objects.create(
            project=self.project,
            applicant=self.invitee,
        )

        self.auth(self.leader)
        application_response = self.client.post(
            f"/api/v1/applications/{application.id}/transition",
            {"action": "accept"},
            format="json",
        )
        self.assertEqual(application_response.status_code, 200)
        self.assertEqual(self.team.members.count(), self.project.max_members)

        self.auth(self.invitee)
        invitation_response = self.client.post(
            f"/api/v1/invitations/{self.invitation.id}/transition",
            {"action": "accept"},
            format="json",
        )

        self.assertEqual(invitation_response.status_code, 200)
        self.assertEqual(invitation_response.data["status"], RequestStatus.ACCEPTED)
        self.assertEqual(
            TeamMember.objects.filter(team=self.team, user=self.invitee).count(),
            1,
        )
        self.assertEqual(self.team.members.count(), self.project.max_members)
        self.assertEqual(
            AuditLog.objects.filter(
                action="invitation.accept",
                target_type="Invitation",
                target_id=str(self.invitation.id),
            ).count(),
            1,
        )

    def test_only_pending_compare_and_swap_can_create_side_effects(self):
        self.auth(self.invitee)
        path = f"/api/v1/invitations/{self.invitation.id}/transition"

        first = self.client.post(path, {"action": "accept"}, format="json")
        retry = self.client.post(path, {"action": "accept"}, format="json")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(TeamMember.objects.filter(team=self.team, user=self.invitee).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                action="invitation.accept",
                target_type="Invitation",
                target_id=str(self.invitation.id),
            ).count(),
            1,
        )

    def test_unrelated_user_cannot_transition_invitation(self):
        self.auth(self.outsider)
        response = self.client.post(
            f"/api/v1/invitations/{self.invitation.id}/transition",
            {"action": "reject"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)


class InvitationTransitionConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.leader = User.objects.create_user(username="concurrent-leader", role=User.Role.LEADER)
        self.invitee = User.objects.create_user(username="concurrent-invitee")
        project = Project.objects.create(
            owner=self.leader,
            title="并发邀请测试",
            description="测试",
            project_type=Project.Type.COURSE,
        )
        self.team = Team.objects.create(project=project, leader=self.leader)
        TeamMember.objects.create(team=self.team, user=self.leader)
        self.invitation = Invitation.objects.create(
            team=self.team,
            inviter=self.leader,
            invitee=self.invitee,
        )
        self.token = Token.objects.create(user=self.invitee)

    def test_concurrent_same_action_writes_membership_and_audit_once(self):
        barrier = Barrier(2)
        path = f"/api/v1/invitations/{self.invitation.id}/transition"

        def accept_invitation():
            close_old_connections()
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
            barrier.wait()
            response = client.post(path, {"action": "accept"}, format="json")
            close_old_connections()
            return response.status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(lambda _index: accept_invitation(), range(2)))

        self.assertEqual(statuses, [200, 200])
        self.assertEqual(TeamMember.objects.filter(team=self.team, user=self.invitee).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                action="invitation.accept",
                target_type="Invitation",
                target_id=str(self.invitation.id),
            ).count(),
            1,
        )

    def test_lock_retry_exhaustion_reads_back_final_state(self):
        """退避耗尽后读取最终状态，不把锁竞争变成 500。"""
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        path = f"/api/v1/invitations/{self.invitation.id}/transition"

        # 另一“并发”请求已经把邀请处理为 accepted。
        Invitation.objects.filter(pk=self.invitation.id).update(
            status=RequestStatus.ACCEPTED
        )

        # 当前请求的写锁始终拿不到，且已耗尽全部重试。
        def locked(*args, **kwargs):
            raise OperationalError("database table is locked")

        with patch.object(InvitationTransitionView, "sqlite_lock_retries", 2), patch.object(
            InvitationTransitionView, "_transition", side_effect=locked
        ):
            response = client.post(path, {"action": "accept"}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "accepted")
        self.assertEqual(TeamMember.objects.filter(team=self.team, user=self.invitee).count(), 0)

    def test_sqlite_busy_is_retryable(self):
        """SQLite 的 busy 与 locked 一样可重试，非 SQLite 不重试。"""
        self.assertTrue(
            InvitationTransitionView._is_retryable_lock(
                OperationalError("database is busy")
            )
        )
        self.assertTrue(
            InvitationTransitionView._is_retryable_lock(
                OperationalError("database is locked")
            )
        )
        with patch("core.views.connection.vendor", "postgresql"):
            self.assertFalse(
                InvitationTransitionView._is_retryable_lock(
                    OperationalError("database is locked")
                )
            )
