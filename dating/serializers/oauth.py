from rest_framework import serializers
from ..models import User, SocialAccount


class FirebaseMatchSerializer(serializers.Serializer):
    matched_uid = serializers.CharField(
        max_length=128,
        required=True,
        help_text="Firebase UID of the user to match with",
    )

    def validate_matched_uid(self, value):
        # Optional: add custom validation rules, e.g., ensure UID format
        if not value.strip():
            raise serializers.ValidationError("matched_uid cannot be empty")
        return value


class FirebaseSignInSerializer(serializers.Serializer):
    """
    The ID token the app gets from Firebase Auth after Google or Apple
    sign-in. The provider is read from the verified token, not from the client.
    """

    firebase_token = serializers.CharField(max_length=8192)
    # Apple shares the person's name once, outside the token; only used to
    # fill in a brand new account
    name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")


class SocialAccountSerializer(serializers.ModelSerializer):
    # The provider's user id stays on the server; the app only needs which
    # providers are connected and with which address
    email = serializers.SerializerMethodField()

    class Meta:
        model = SocialAccount
        fields = ["id", "provider", "email", "is_active", "created_at"]
        read_only_fields = fields

    def get_email(self, obj):
        return (obj.provider_data or {}).get("email") or ""


class UserProfileWithSocialSerializer(serializers.ModelSerializer):
    social_accounts = SocialAccountSerializer(many=True, read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "name",
            "gender",
            "age",
            "location",
            "bio",
            "is_matchmaker",
            "social_accounts",
        ]
        read_only_fields = ["id", "email"]


