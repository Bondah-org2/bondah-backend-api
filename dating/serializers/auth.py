from ..models.users import PasswordResetPurpose
import logging
from rest_framework import serializers
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from datetime import timedelta
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken
from django.shortcuts import get_object_or_404
from django.db import transaction
from ..models import User, EmailVerification, PhoneVerification, PasswordResetOTP
from ..services.auth_service import normalize_email, password_problem
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)


class NormalizedEmailField(serializers.EmailField):
    """Emails are stored in lowercase, so every input is lowercased too."""

    def to_internal_value(self, data):
        return normalize_email(super().to_internal_value(data))


# class JobListSerializer(serializers.ModelSerializer):
#     jobType = serializers.CharField(source="job_type")
#     salaryRange = serializers.CharField(source="salary_range")
#     createdAt = serializers.DateTimeField(source="created_at")

#     class Meta:
#         model = Job
#         fields = [
#             "id",
#             "title",
#             "jobType",
#             "category",
#             "status",
#             "salaryRange",
#             "createdAt",
#         ]
class UserLoginRequestSerializer(serializers.Serializer):
    email = NormalizedEmailField()
    password = serializers.CharField(trim_whitespace=False, max_length=128)


class UserLogoutRequestSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(required=False)


class TokensSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()


class TokenRefreshRequestSerializer(serializers.Serializer):
    refresh_token = serializers.CharField()


# Custom Authentication Serializers for Mobile App
class CustomRegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, validators=[validate_password])
    password_confirm = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = (
            "email",
            "password",
            "password_confirm",
        )
        extra_kwargs = {
            "email": {"required": True},
            "name": {"required": True},
        }

    def validate(self, attrs):
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError("Passwords don't match.")
        return attrs

    def create(self, validated_data):
        validated_data.pop("password_confirm")
        password = validated_data.pop("password")

        # Generate a username if not provided
        username = validated_data.get("email") or validated_data.get("name")
        if not User.objects.filter(username=username).exists():
            print("Creating user...")
            user = User.objects.create_user(
                username=username, password=password, **validated_data
            )
            return user
        else:
            raise serializers.ValidationError('User Already exist')


class CustomLoginSerializer(serializers.Serializer):
    email = NormalizedEmailField()
    password = serializers.CharField(trim_whitespace=False)

    def validate(self, attrs):
        email = attrs.get("email")
        password = attrs.get("password")

        if email and password:
            user = authenticate(email=email, password=password)
            if not user:
                # Signing in during the 30-day grace period cancels a deletion
                from ..services import account_service

                user = account_service.find_for_sign_in(email, password)
                if user:
                    attrs["deletion_cancelled"] = account_service.cancel_deletion(user)
            if not user:
                raise serializers.ValidationError("Invalid credentials.")
            if not user.is_active:
                raise serializers.ValidationError("User account is disabled.")
            if user.status == "banned":
                from ..authentication import AccountBanned

                raise AccountBanned({
                    "detail": user.status_reason or AccountBanned.default_detail,
                    "code": "account_banned",
                })
            attrs["user"] = user
            return attrs
        else:
            raise serializers.ValidationError("Must include email and password.")


class PasswordResetSerializer(serializers.Serializer):
    # What the code is for is decided by the endpoint, never by the client
    email = NormalizedEmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    reset_token = serializers.UUIDField()
    new_password = serializers.CharField(trim_whitespace=False, max_length=128)
    new_password_confirm = serializers.CharField(trim_whitespace=False, max_length=128)

    def validate(self, attrs):
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError({"new_password_confirm": "Passwords do not match."})
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False, max_length=128)
    new_password = serializers.CharField(trim_whitespace=False, max_length=128)
    new_password_confirm = serializers.CharField(trim_whitespace=False, max_length=128)

    def validate(self, attrs):
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError({"new_password_confirm": "Passwords do not match."})
        return attrs


class ChangeEmailSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False, max_length=128)
    new_email = NormalizedEmailField()


class ChangeLoginInfoSerializer(serializers.Serializer):
    """Older combined endpoint; the app uses change-password/ and change-email/."""

    current_password = serializers.CharField(trim_whitespace=False, max_length=128)
    new_email = NormalizedEmailField(required=False)
    new_password = serializers.CharField(required=False, trim_whitespace=False, max_length=128)

    def validate(self, attrs):
        if not attrs.get("new_email") and not attrs.get("new_password"):
            raise serializers.ValidationError("Send a new email or a new password.")
        return attrs


class TwoStepVerifyOTPSerializer(serializers.Serializer):
    otp = serializers.CharField(max_length=6)


class PasswordResetResendSerializer(serializers.Serializer):
    email = NormalizedEmailField()


class OTPSerializer(serializers.Serializer):
    otp = serializers.CharField(max_length=6)
    email = NormalizedEmailField()


# Email signup: these only check the shape of the input. The rules (codes,
# waits, account creation, the 18+ check) live in services.registration_service.

class RegisterRequestOTPSerializer(serializers.Serializer):
    email = NormalizedEmailField()


class VerifyOTPSerializer(serializers.Serializer):
    email = NormalizedEmailField()
    otp_code = serializers.RegexField(r"^\s*\d{6}\s*$", error_messages={"invalid": "Enter the 6-digit code."})


class ConfirmRegistrationSerializer(serializers.Serializer):
    registration_token = serializers.UUIDField()
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)
    password_confirm = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)

    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        """The shared rules in auth_service.password_problem."""
        problem = password_problem(v)
        if problem:
            raise serializers.ValidationError(problem)
        return v


class ResendEmailOTPSerializer(serializers.Serializer):
    registration_token = serializers.UUIDField()


class VerifyAgeSerializer(serializers.Serializer):
    registration_token = serializers.UUIDField(required=True)
    date_of_birth = serializers.DateField(required=True)


class EmailVerificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailVerification
        fields = ["id", "email", "is_verified", "created_at", "expires_at"]
        read_only_fields = ["id", "created_at", "expires_at"]


class PhoneVerificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PhoneVerification
        fields = [
            "id",
            "phone_number",
            "country_code",
            "is_verified",
            "created_at",
            "expires_at",
        ]
        read_only_fields = ["id", "created_at", "expires_at"]


class ResendOTPSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=["email", "phone"])
    identifier = serializers.CharField()  # email or phone number

    def validate_type(self, value):
        if value not in ["email", "phone"]:
            raise serializers.ValidationError("Type must be 'email' or 'phone'")
        return value
