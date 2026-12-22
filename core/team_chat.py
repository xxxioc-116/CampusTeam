from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Team, TeamMember, TeamMessage


class TeamMessageSerializer(serializers.ModelSerializer):
    sender_name = serializers.CharField(source="sender.display_name", read_only=True)

    class Meta:
        model = TeamMessage
        fields = ["id", "sender_name", "body", "created_at"]
        read_only_fields = ["id", "created_at"]


class TeamChatView(APIView):
    permission_classes = [IsAuthenticated]

    def get_team(self, request, pk):
        team = get_object_or_404(Team, pk=pk)
        if not TeamMember.objects.filter(team=team, user=request.user).exists():
            raise PermissionDenied("只有团队成员可以使用聊天")
        return team

    def get(self, request, pk):
        team = self.get_team(request, pk)
        latest = list(team.messages.select_related("sender").order_by("-id")[:50])
        return Response(TeamMessageSerializer(reversed(latest), many=True).data)

    def post(self, request, pk):
        team = self.get_team(request, pk)
        serializer = TeamMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(team=team, sender=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
