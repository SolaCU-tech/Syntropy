from rest_framework import serializers

from .models import ChangeProposal


class ChangeProposalSerializer(serializers.ModelSerializer):
    can_undo = serializers.SerializerMethodField(help_text="Applied and nothing depends on it.")
    undo_blockers = serializers.SerializerMethodField(
        help_text="Why it can't be undone now, in plain words."
    )

    class Meta:
        model = ChangeProposal
        fields = [
            "id",
            "kind",
            "source",
            "title",
            "explanation",
            "evidence",
            "risk",
            "status",
            "impact",
            "error",
            "later_until",
            "decided_at",
            "applied_at",
            "undone_at",
            "created_at",
            "can_undo",
            "undo_blockers",
        ]
        read_only_fields = fields

    def _blockers(self, obj) -> list[str]:
        if obj.status != ChangeProposal.Status.APPLIED:
            return []
        cache = self.context.setdefault("_blockers", {})
        if obj.pk not in cache:
            from .engine import blockers

            cache[obj.pk] = blockers(obj)
        return cache[obj.pk]

    def get_can_undo(self, obj) -> bool:
        return obj.status == ChangeProposal.Status.APPLIED and not self._blockers(obj)

    def get_undo_blockers(self, obj) -> list[str]:
        return self._blockers(obj)
