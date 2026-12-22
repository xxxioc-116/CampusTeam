import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import (
    Application, Project, RecommendationProfile, RecommendationRequirement,
    Team, TeamMember, User,
)


class Command(BaseCommand):
    help = "Import the optional synthetic CampusTeam classroom demo."

    @transaction.atomic
    def handle(self, *args, **options):
        password = os.environ.get("CAMPUS_SHOWCASE_PASSWORD", "")
        if len(password) < 12:
            raise CommandError("Set CAMPUS_SHOWCASE_PASSWORD to at least 12 characters.")
        data_path = Path(__file__).resolve().parents[3] / "demo" / "showcase.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        users = {}
        for row in data["users"]:
            user, created = User.objects.get_or_create(
                username=row["username"],
                defaults={"display_name": row["display_name"], "role": row["role"]},
            )
            if created:
                user.set_password(password)
                user.save(update_fields=["password"])
            if row["profile"]:
                RecommendationProfile.objects.get_or_create(user=user, defaults=row["profile"])
            users[row["username"]] = user

        projects = {}
        for row in data["projects"]:
            project, _ = Project.objects.get_or_create(
                owner=users[row["owner"]], title=row["title"], defaults=row["fields"]
            )
            team, _ = Team.objects.get_or_create(project=project, defaults={"leader": project.owner})
            TeamMember.objects.get_or_create(team=team, user=project.owner)
            RecommendationRequirement.objects.get_or_create(team=team, defaults=row["requirement"])
            projects[row["owner"]] = project

        for row in data["applications"]:
            project = projects[row["owner"]]
            applicant = users[row["applicant"]]
            if not Application.objects.filter(project=project, applicant=applicant).exists():
                Application.objects.create(project=project, applicant=applicant, message=row["message"])

        count = sum(row["role"] == User.Role.STUDENT for row in data["users"])
        self.stdout.write(self.style.SUCCESS(f"Demo ready: {len(projects)} projects, {count} student profiles."))
