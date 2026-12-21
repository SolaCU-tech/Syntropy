from rest_framework import serializers

from .models import Role, Workspace


class WorkspaceSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    role = serializers.ChoiceField(choices=Role.choices, read_only=True)
    table_access = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        read_only=True,
        help_text="The tables you can see, or null for every table.",
    )

    class Meta:
        model = Workspace
        fields = [
            "id",
            "name",
            "slug",
            "status",
            "timezone",
            "currency",
            "organization_name",
            "role",
            "table_access",
            "created_at",
        ]
        read_only_fields = fields


CURRENCIES = ["NGN", "GHS", "KES", "ZAR", "XOF", "USD", "GBP", "EUR"]


class WorkspaceUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    timezone = serializers.CharField(max_length=64, required=False)
    currency = serializers.ChoiceField(choices=CURRENCIES, required=False)

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the workspace a name.")
        return value

    def validate_timezone(self, value: str) -> str:
        from zoneinfo import available_timezones

        if value not in available_timezones():
            raise serializers.ValidationError("Choose a time zone from the list.")
        return value


class MySettingsSerializer(serializers.Serializer):
    weekly_digest = serializers.BooleanField(
        help_text="Get last week's numbers by email every Monday morning."
    )
    digest_available = serializers.BooleanField(
        read_only=True, help_text="Only owners and admins get the weekly digest."
    )


class WorkspaceDeleteSerializer(serializers.Serializer):
    confirm_name = serializers.CharField(
        max_length=120, help_text="The workspace's name, typed by the owner to confirm."
    )


class DeletedWorkspaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    deleted_at = serializers.DateTimeField()
    purge_after = serializers.DateTimeField(help_text="When it is removed for good.")


class WorkspaceCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    organization_name = serializers.CharField(max_length=120, required=False)


class MemberSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The membership ID.")
    user_id = serializers.IntegerField()
    name = serializers.CharField()
    email = serializers.EmailField(allow_blank=True)
    role = serializers.ChoiceField(choices=Role.choices)
    table_access = serializers.ListField(child=serializers.CharField(), allow_null=True)
    joined_at = serializers.DateTimeField()
    is_you = serializers.BooleanField()


class InvitationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Role.choices)
    table_access = serializers.ListField(child=serializers.CharField(), allow_null=True)
    invited_by = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    expired = serializers.BooleanField()


class MembersSerializer(serializers.Serializer):
    members = MemberSerializer(many=True)
    invitations = InvitationSerializer(many=True)


class InviteRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=["admin", "editor", "viewer"])
    table_access = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        required=False,
        default=None,
        help_text="Table IDs an editor or viewer may see; null for every table.",
    )


class MemberUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=["admin", "editor", "viewer"], required=False)
    table_access = serializers.ListField(
        child=serializers.CharField(), allow_null=True, required=False
    )


class InvitationPreviewSerializer(serializers.Serializer):
    workspace_name = serializers.CharField()
    invited_by = serializers.CharField(allow_null=True)
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Role.choices)
    expired = serializers.BooleanField()


class AcceptSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=100)
