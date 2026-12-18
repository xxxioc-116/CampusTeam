from django.db import transaction
from django.db.models import F
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from .models import Application, AuditLog, Invitation, Project, RequestStatus, TeamMember


def audit(actor, action, target, **details):
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        target_type=target.__class__.__name__,
        target_id=str(target.pk),
        details=details,
    )


class InvitationAlreadyProcessed(APIException):
    status_code = 409
    default_code = "invitation_already_processed"
    default_detail = "邀请已处理，请勿重复操作"


def transition_request(instance, action, actor):
    project_id = instance.project_id if isinstance(instance, Application) else instance.team.project_id
    return _transition_request(instance, action, actor, project_id)


@transaction.atomic
def _transition_request(instance, action, actor, project_id):
    # Both request types acquire the same database write lock before reading
    # capacity or request status. The UPDATE also serializes SQLite writers.
    Project.objects.filter(pk=project_id).update(max_members=F("max_members"))
    instance.refresh_from_db(fields=["status"])
    if instance.status != RequestStatus.PENDING:
        if isinstance(instance, Invitation):
            raise InvitationAlreadyProcessed()
        raise ValidationError("该记录已处理，不能重复操作")

    if isinstance(instance, Application):
        is_owner = instance.project.owner_id == actor.id
        if action == "withdraw":
            if instance.applicant_id != actor.id:
                raise PermissionDenied("仅申请人可以撤回")
            instance.status = RequestStatus.WITHDRAWN
        elif action in {"accept", "reject"}:
            if not is_owner:
                raise PermissionDenied("仅项目负责人可以处理申请")
            instance.status = RequestStatus.ACCEPTED if action == "accept" else RequestStatus.REJECTED
            if action == "accept":
                _add_member(project_id, instance.applicant_id)
        else:
            raise ValidationError("不支持的操作")
    elif isinstance(instance, Invitation):
        if action == "withdraw":
            if instance.inviter_id != actor.id:
                raise PermissionDenied("仅邀请人可以撤回")
            instance.status = RequestStatus.WITHDRAWN
        elif action in {"accept", "reject"}:
            if instance.invitee_id != actor.id:
                raise PermissionDenied("仅被邀请人可以处理邀请")
            instance.status = RequestStatus.ACCEPTED if action == "accept" else RequestStatus.REJECTED
            if action == "accept":
                _add_member(project_id, instance.invitee_id)
        else:
            raise ValidationError("不支持的操作")
    instance.save(update_fields=["status", "updated_at"])
    audit(actor, f"{instance.__class__.__name__.lower()}.{action}", instance, status=instance.status)
    return instance


def _add_member(project_id, user_id):
    project = Project.objects.select_related("team").get(pk=project_id)
    members = TeamMember.objects.filter(team_id=project.team.id)
    if members.filter(user_id=user_id).exists():
        return
    if members.count() >= project.max_members:
        raise ValidationError("团队人数已满")
    members.create(team_id=project.team.id, user_id=user_id)

