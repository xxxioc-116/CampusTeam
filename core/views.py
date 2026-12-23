from time import sleep

from django.db import OperationalError, connection, transaction
from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone
from rest_framework import generics, status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .models import Application, AuditLog, Invitation, Project, RequestStatus, Team, TeamMember, User
from .permissions import IsAdminRole, IsProjectOwnerOrReadOnly
from .serializers import (
    ApplicationSerializer,
    InvitationSerializer,
    LoginSerializer,
    ProjectSerializer,
    RegisterSerializer,
    StatusTransitionSerializer,
    UserSerializer,
)
from .services import audit, transition_request


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    return Response({"status": "ok", "service": "CampusTeam API"})


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]

    def perform_create(self, serializer):
        user = serializer.save()
        audit(user, "auth.register", user)


class LoginView(generics.GenericAPIView):
    serializer_class = LoginSerializer
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        token, _ = Token.objects.get_or_create(user=user)
        audit(user, "auth.login", user)
        return Response({"token": token.key, "user": UserSerializer(user).data})


class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user

    def perform_update(self, serializer):
        user = serializer.save()
        audit(self.request.user, "profile.update", user)


class ProjectViewSet(viewsets.ModelViewSet):
    serializer_class = ProjectSerializer
    permission_classes = [IsAuthenticated, IsProjectOwnerOrReadOnly]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        membership = TeamMember.objects.filter(team__project=OuterRef("pk"), user=self.request.user)
        owner_memberships = TeamMember.objects.only("user_id", "team_id").order_by("team_id")
        qs = Project.objects.select_related("owner", "team").prefetch_related(
            Prefetch("owner__team_memberships", queryset=owner_memberships, to_attr="ordered_memberships")
        ).annotate(can_view_team=Exists(membership))
        keyword = self.request.query_params.get("keyword", "").strip()
        project_type = self.request.query_params.get("type", "").strip()
        project_status = self.request.query_params.get("status", "").strip()
        if keyword:
            qs = qs.filter(Q(title__icontains=keyword) | Q(description__icontains=keyword))
        if project_type:
            valid = {choice for choice, _ in Project.Type.choices}
            if project_type not in valid:
                from rest_framework.exceptions import ValidationError
                raise ValidationError({"type": "非法项目类型"})
            qs = qs.filter(project_type=project_type)
        if project_status:
            valid = {choice for choice, _ in Project.Status.choices}
            if project_status not in valid:
                from rest_framework.exceptions import ValidationError
                raise ValidationError({"status": "非法项目状态"})
            qs = qs.filter(status=project_status)
        return qs

    def perform_create(self, serializer):
        project = serializer.save()
        audit(self.request.user, "project.create", project)

    def perform_update(self, serializer):
        project = serializer.save()
        audit(self.request.user, "project.update", project)

    @action(detail=True, methods=["post"], url_path="applications")
    def applications(self, request, pk=None):
        project = self.get_object()
        if project.owner_id == request.user.id or TeamMember.objects.filter(team=project.team, user=request.user).exists():
            return Response({"code": "invalid_application", "message": "团队成员不能申请自己的团队", "details": {}}, status=400)
        serializer = ApplicationSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        if Application.objects.filter(project=project, applicant=request.user, status="pending").exists():
            return Response({"code": "duplicate_application", "message": "已有待处理申请", "details": {}}, status=409)
        application = serializer.save(project=project, applicant=request.user)
        audit(request.user, "application.create", application)
        return Response(ApplicationSerializer(application).data, status=status.HTTP_201_CREATED)


class TeamApplicationListView(generics.ListAPIView):
    serializer_class = ApplicationSerializer
    pagination_class = None

    def get_queryset(self):
        team = generics.get_object_or_404(Team.objects.select_related("project"), pk=self.kwargs["pk"])
        user = self.request.user
        if team.project.owner_id != user.id:
            raise PermissionDenied("仅项目负责人可以查看入队申请")
        return Application.objects.filter(
            project_id=team.project_id, status=RequestStatus.PENDING
        ).select_related("applicant").order_by("created_at", "pk")


class ApplicationTransitionView(generics.GenericAPIView):
    serializer_class = StatusTransitionSerializer

    def post(self, request, pk):
        instance = generics.get_object_or_404(Application.objects.select_related("project", "applicant", "project__team"), pk=pk)
        serializer = self.get_serializer(data=request.data, context={"instance": instance})
        serializer.is_valid(raise_exception=True)
        transition_request(instance, serializer.validated_data["action"], request.user)
        return Response(ApplicationSerializer(instance).data)


class TeamInvitationView(generics.GenericAPIView):
    serializer_class = InvitationSerializer

    def post(self, request, pk):
        team = generics.get_object_or_404(Team.objects.select_related("project", "leader"), pk=pk)
        if team.leader_id != request.user.id and request.user.role != User.Role.ADMIN:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("仅队长可以邀请成员")
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invitee = serializer.validated_data["invitee"]
        if TeamMember.objects.filter(team=team, user=invitee).exists():
            return Response({"code": "already_member", "message": "该用户已是团队成员", "details": {}}, status=409)
        if Invitation.objects.filter(team=team, invitee=invitee, status="pending").exists():
            return Response({"code": "duplicate_invitation", "message": "已有待处理邀请", "details": {}}, status=409)
        invitation = serializer.save(team=team, inviter=request.user)
        audit(request.user, "invitation.create", invitation)
        return Response(InvitationSerializer(invitation).data, status=201)


class ReceivedInvitationListView(generics.ListAPIView):
    serializer_class = InvitationSerializer
    pagination_class = None

    def get_queryset(self):
        return Invitation.objects.filter(invitee=self.request.user).select_related(
            "team", "team__project", "inviter", "invitee"
        ).order_by("-created_at")


class InvitationTransitionView(generics.GenericAPIView):
    serializer_class = StatusTransitionSerializer
    sqlite_lock_retries = 5
    lock_backoff_base = 0.01

    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data["action"]
        target_status = {
            "accept": RequestStatus.ACCEPTED,
            "reject": RequestStatus.REJECTED,
            "withdraw": RequestStatus.WITHDRAWN,
        }[action]
        ownership = (
            {"inviter_id": request.user.id}
            if action == "withdraw"
            else {"invitee_id": request.user.id}
        )

        for attempt in range(self.sqlite_lock_retries):
            try:
                return self._transition(request, pk, action, target_status, ownership)
            except OperationalError as exc:
                if not self._is_retryable_lock(exc):
                    raise
                if attempt + 1 < self.sqlite_lock_retries:
                    sleep(self.lock_backoff_base * (2**attempt))
                    continue
                # 退避耗尽：不再把 SQLite 锁竞争变成 500，重新读取最终状态并按幂等语义返回。
                return self._read_back(request, pk, action, target_status)

    @staticmethod
    def _is_retryable_lock(exc):
        """识别 SQLite 的 locked / busy 两类锁冲突，其他数据库异常照常抛出。"""
        if connection.vendor != "sqlite":
            return False
        message = str(exc).lower()
        return "locked" in message or "busy" in message

    @staticmethod
    def _read_back(request, pk, action, target_status):
        """锁冲突重试耗尽后的兜底：读取邀请当前状态，保证同一操作返回同一最终状态。"""
        instance = generics.get_object_or_404(
            Invitation.objects.select_related(
                "team", "team__project", "invitee", "inviter"
            ),
            pk=pk,
        )
        if action == "withdraw" and instance.inviter_id != request.user.id:
            raise PermissionDenied("仅邀请人可以撤回")
        if action in {"accept", "reject"} and instance.invitee_id != request.user.id:
            raise PermissionDenied("仅被邀请人可以处理邀请")

        if instance.status == target_status:
            return Response(InvitationSerializer(instance).data)
        if instance.status != RequestStatus.PENDING:
            return Response(
                {
                    "code": "invitation_already_processed",
                    "message": "邀请已由其他操作处理",
                    "details": {},
                },
                status=409,
            )
        # 仍为 pending：让客户端按 409 重新加载状态，而不是返回 500。
        return Response(
            {
                "code": "invitation_transition_in_progress",
                "message": "邀请状态更新仍在进行，请稍后重新加载状态",
                "details": {},
            },
            status=409,
        )

    @staticmethod
    def _transition(request, pk, action, target_status, ownership):
        with transaction.atomic():
            if action == "accept":
                # Applications and invitations must acquire the same project
                # write lock before checking capacity. This preserves the
                # last-slot guarantee added by the team-capacity workflow,
                # while the invitation CAS below still owns idempotency.
                project_id = (
                    Invitation.objects.filter(pk=pk)
                    .values_list("team__project_id", flat=True)
                    .first()
                )
                if project_id is not None:
                    Project.objects.filter(pk=project_id).update(
                        max_members=F("max_members")
                    )
            # Perform the state claim as the first database operation.  Unlike
            # select_for_update(), this conditional UPDATE is effective on
            # SQLite as well as PostgreSQL: only one request can change a
            # pending invitation, and only that request may emit membership
            # and audit side effects.
            updated = Invitation.objects.filter(
                pk=pk,
                status=RequestStatus.PENDING,
                **ownership,
            ).update(
                status=target_status,
                updated_at=timezone.now(),
            )
            instance = generics.get_object_or_404(
                Invitation.objects.select_related(
                    "team", "team__project", "invitee", "inviter"
                ),
                pk=pk,
            )

            if action == "withdraw" and instance.inviter_id != request.user.id:
                raise PermissionDenied("仅邀请人可以撤回")
            if action in {"accept", "reject"} and instance.invitee_id != request.user.id:
                raise PermissionDenied("仅被邀请人可以处理邀请")

            if not updated:
                if instance.status == target_status:
                    return Response(InvitationSerializer(instance).data)
                return Response(
                    {
                        "code": "invitation_already_processed",
                        "message": "邀请已由其他操作处理",
                        "details": {},
                    },
                    status=409,
                )

            if action == "accept":
                membership_exists = instance.team.members.filter(
                    user=instance.invitee
                ).exists()
                if not membership_exists:
                    if instance.team.members.count() >= instance.team.project.max_members:
                        raise ValidationError("团队人数已满")
                    TeamMember.objects.create(team=instance.team, user=instance.invitee)
            audit(request.user, f"invitation.{action}", instance, status=instance.status)
            return Response(InvitationSerializer(instance).data)


class AuditLogView(generics.ListAPIView):
    permission_classes = [IsAdminRole]

    def get_queryset(self):
        return AuditLog.objects.select_related("actor").all()

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset())
        data = [{
            "id": item.id,
            "actor": item.actor.username if item.actor else None,
            "action": item.action,
            "target_type": item.target_type,
            "target_id": item.target_id,
            "details": item.details,
            "created_at": item.created_at,
        } for item in page]
        return self.get_paginated_response(data)

