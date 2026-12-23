import os
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import Application, AuditLog, Project, RecommendationProfile, Team, TeamMember, User


PASSWORD = "Campus-test-only-123!"
NEW_PASSWORD = "Campus-test-only-456!"
RESET_PASSWORD = "Campus-test-only-789!"
PROJECTS = "/api/v1/projects"
AUTH = "/api/v1/auth/password/"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ShowcaseTests(TestCase):
    def setUp(self):
        self.leader = User.objects.create_user(username="test_lead", password=PASSWORD)
        self.member = User.objects.create_user(username="test_member")
        self.client = APIClient()
        self.client.force_authenticate(self.leader)

    def publish(self, title):
        response = self.client.post(PROJECTS, {
            "title": title, "description": "Test recruiting", "project_type": "course", "max_members": 4,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def test_publish_assigns_team_leader_and_records_membership(self):
        project = self.publish("First project")
        self.leader.refresh_from_db()
        self.assertEqual(self.leader.role, User.Role.LEADER)
        team = Team.objects.get(pk=project["team_id"])
        self.assertEqual(team.project_id, project["id"])
        self.assertEqual(team.leader, self.leader)
        self.assertTrue(project["can_view_team"])
        self.assertTrue(TeamMember.objects.filter(team=team, user=self.leader).exists())
        self.assertTrue(hasattr(team, "recommendation_requirement"))

    def test_project_list_query_count_does_not_scale_with_distinct_owners(self):
        team_id = self.publish("Visible for member")["team_id"]
        TeamMember.objects.create(team_id=team_id, user=self.member)
        self.client.force_authenticate(self.member)
        with CaptureQueriesContext(connection) as small:
            response = self.client.get(PROJECTS, {"page_size": 100})
        self.assertEqual(response.status_code, 200)
        for i in range(59):
            owner = User.objects.create(username=f"test_owner_{i}")
            project = Project.objects.create(owner=owner, title=f"Project {i}", project_type="course")
            team = Team.objects.create(project=project, leader=owner)
            TeamMember.objects.create(team=team, user=owner)
        with CaptureQueriesContext(connection) as large:
            response = self.client.get(PROJECTS, {"page_size": 100})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 60)
        self.assertEqual(len(small), len(large))
        self.assertLessEqual(len(large), 4)
        visible = [row for row in response.data["results"] if row["can_view_team"]]
        self.assertEqual([row["team_id"] for row in visible], [team_id])
        self.assertEqual(visible[0]["owner"]["team_id"], team_id)

    def test_chat_requires_membership_and_returns_messages_in_order(self):
        team_id = self.publish("Chat project")["team_id"]
        url = f"/api/v1/teams/{team_id}/chat"
        self.assertEqual(self.client.post(url, {"body": "Hello"}, format="json").status_code, 201)
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"body": "Forbidden"}, format="json").status_code, 403)
        TeamMember.objects.create(team_id=team_id, user=self.member)
        self.assertEqual(self.client.post(url, {"body": "  "}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"body": "Reply"}, format="json").status_code, 201)
        self.assertEqual([row["body"] for row in self.client.get(url).data], ["Hello", "Reply"])

    def test_change_revokes_token_and_audits_without_secrets(self):
        token = Token.objects.create(user=self.leader)
        response = self.client.post(AUTH + "change", {
            "current_password": "wrong", "new_password": NEW_PASSWORD,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "invalid_current_password")
        self.assertEqual(set(response.data), {"code", "message", "details"})
        response = self.client.post(AUTH + "change", {
            "current_password": PASSWORD, "new_password": NEW_PASSWORD,
        }, format="json")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Token.objects.filter(pk=token.pk).exists())
        self.leader.refresh_from_db()
        self.assertTrue(self.leader.check_password(NEW_PASSWORD))
        event = AuditLog.objects.get(action="account.password_changed")
        self.assertEqual(event.actor, self.leader)
        self.assertEqual(event.details, {})

    def test_recovery_requires_password_and_is_bound_to_account_and_single_use(self):
        url = AUTH + "recovery-code"
        self.assertEqual(self.client.post(url, {"current_password": "wrong"}).status_code, 400)
        issued = self.client.post(url, {"current_password": PASSWORD})
        self.assertEqual(issued.status_code, 200)
        self.assertEqual(issued["Cache-Control"], "no-store")
        token = Token.objects.create(user=self.leader)
        self.client.force_authenticate(None)
        values = {"username": self.member.username, "recovery_code": issued.data["recovery_code"],
                  "new_password": RESET_PASSWORD}
        invalid = self.client.post(AUTH + "reset", values)
        self.assertEqual(invalid.data["code"], "invalid_recovery_code")
        values["username"] = self.leader.username
        self.assertEqual(self.client.post(AUTH + "reset", values).status_code, 204)
        self.assertFalse(Token.objects.filter(pk=token.pk).exists())
        self.assertEqual(self.client.post(AUTH + "reset", values).status_code, 400)
        event = AuditLog.objects.get(action="account.password_reset")
        self.assertEqual(event.actor, self.leader)
        self.assertEqual(event.details, {})

    def test_showcase_import_is_idempotent_and_preserves_existing_password(self):
        def counts():
            return Project.objects.count(), RecommendationProfile.objects.count(), Application.objects.count()

        with patch.dict(os.environ, {"CAMPUS_SHOWCASE_PASSWORD": PASSWORD}):
            call_command("seed_showcase", stdout=StringIO())
        user = User.objects.get(username="show_stu_c44f86_01")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(counts(), (60, 108, 1))
        with patch.dict(os.environ, {"CAMPUS_SHOWCASE_PASSWORD": NEW_PASSWORD}):
            call_command("seed_showcase", stdout=StringIO())
        self.assertEqual(counts(), (60, 108, 1))
        user.refresh_from_db()
        self.assertTrue(user.check_password(PASSWORD))
