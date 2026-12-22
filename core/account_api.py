from django.contrib.auth import password_validation
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import User
from .services import audit


class RecoveryTokens(PasswordResetTokenGenerator):
    key_salt = "campusteam.account.recovery"


recovery_tokens = RecoveryTokens()


class PasswordChangeInput(serializers.Serializer):
    current_password = serializers.CharField(max_length=256, trim_whitespace=False)
    new_password = serializers.CharField(min_length=8, max_length=256, trim_whitespace=False)


class PasswordResetInput(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    recovery_code = serializers.CharField(max_length=128)
    new_password = serializers.CharField(min_length=8, max_length=256, trim_whitespace=False)


def invalid(code, message):
    return Response({"code": code, "message": message, "details": {}}, status=400)


def save_password(user, value, action):
    try:
        password_validation.validate_password(value, user=user)
    except ValidationError as exc:
        return invalid("weak_password", " ".join(exc.messages))
    user.set_password(value)
    user.save(update_fields=["password"])
    Token.objects.filter(user=user).delete()
    audit(user, action, user)
    return Response(status=204)


class AccountPasswordView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        values = PasswordChangeInput(data=request.data)
        if not values.is_valid():
            return invalid("invalid_password_change", "请输入当前密码和 8–256 位新密码。")
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if not user.check_password(values.validated_data["current_password"]):
            return invalid("invalid_current_password", "当前密码不正确。")
        return save_password(user, values.validated_data["new_password"], "account.password_changed")


class RecoveryCodeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        password = request.data.get("current_password")
        if not isinstance(password, str) or len(password) > 256 or not request.user.check_password(password):
            return invalid("invalid_current_password", "请输入正确的当前密码。")
        response = Response({"recovery_code": recovery_tokens.make_token(request.user)})
        response["Cache-Control"] = "no-store"
        return response


class PasswordResetView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @transaction.atomic
    def post(self, request):
        values = PasswordResetInput(data=request.data)
        if not values.is_valid():
            return invalid("invalid_password_reset", "请输入用户名、恢复码和 8–256 位新密码。")
        data = values.validated_data
        user = User.objects.select_for_update().filter(username=data["username"], is_active=True).first()
        if not recovery_tokens.check_token(user, data["recovery_code"]):
            return invalid("invalid_recovery_code", "用户名或恢复码错误，或者恢复码已失效。")
        return save_password(user, data["new_password"], "account.password_reset")
