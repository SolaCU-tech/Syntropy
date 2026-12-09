"""Members, roles, table access and invitations (spec sections 5 and 15)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.audit.log import record

from .models import Invitation, Membership, Role, Workspace

INVITE_DAYS = 7
LIMITED_ROLES = (Role.EDITOR, Role.VIEWER)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _name(user) -> str:
    return user.get_full_name() or user.get_username()


def clean_access(workspace: Workspace, role: str, table_access: Any) -> list[str] | None:
    """None (every table) for owners and admins; otherwise known table IDs, or None."""
    if role not in LIMITED_ROLES or table_access is None:
        return None
    if not isinstance(table_access, list) or not table_access:
        raise ValidationError({"table_access": ["Pick at least one table, or allow every table."]})
    from apps.storage.errors import StorageError
    from apps.storage.schema import active_schema

    try:
        known = {t.id for t in active_schema(workspace).ssd.tables}
    except StorageError:
        raise ValidationError(
            {"table_access": ["Tables can be chosen once the workspace has its structure."]}
        ) from None
    unknown = [t for t in table_access if t not in known]
    if unknown:
        raise ValidationError({"table_access": [f"Unknown tables: {', '.join(unknown)}."]})
    return sorted(set(table_access))


def _check_role_change(actor_role: str, role: str) -> None:
    if role == Role.OWNER:
        raise ValidationError({"role": ["A workspace has one owner; that can't be given here."]})
    if role not in Role.values:
        raise ValidationError({"role": ["Choose admin, editor or viewer."]})
    if actor_role != Role.OWNER and role == Role.ADMIN:
        raise PermissionDenied("Only the owner can make someone an admin.")


def invite(
    workspace: Workspace,
    actor,
    actor_role: str,
    *,
    email: str,
    role: str,
    table_access=None,
) -> tuple[Invitation, str]:
    email = email.strip().lower()
    _check_role_change(actor_role, role)
    if Membership.objects.filter(workspace=workspace, user__email__iexact=email).exists():
        raise ValidationError({"email": ["This person is already a member."]})
    access = clean_access(workspace, role, table_access)
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        # A new invitation replaces any earlier one for the same address.
        Invitation.objects.filter(
            workspace=workspace, email=email, accepted_at__isnull=True
        ).delete()
        invitation = Invitation.objects.create(
            workspace=workspace,
            email=email,
            role=role,
            table_access=access,
            token_hash=_hash(token),
            invited_by=actor,
            expires_at=timezone.now() + timedelta(days=INVITE_DAYS),
        )
        record(
            workspace,
            "member_invited",
            f"Invited {email} as {role}",
            actor=actor,
            data={"email": email, "role": role, "table_access": access},
        )
        from apps.notifications.email import send_member_invite

        send_member_invite(
            to=email,
            workspace=workspace,
            invited_by=actor,
            accept_url=f"{settings.FRONTEND_URL}/invite/{token}",
        )
    return invitation, token


def find_invitation(token: str) -> Invitation:
    invitation = (
        Invitation.objects.select_related("workspace", "invited_by")
        .filter(token_hash=_hash(token), accepted_at__isnull=True)
        .first()
    )
    if invitation is None or invitation.workspace.status == Workspace.Status.ARCHIVED:
        raise NotFound("This invitation isn't valid any more. Ask for a new one.")
    return invitation


def accept(token: str, user) -> Membership:
    invitation = find_invitation(token)
    if invitation.expires_at < timezone.now():
        raise ValidationError({"token": ["This invitation has expired. Ask for a new one."]})
    if (user.email or "").lower() != invitation.email:
        raise PermissionDenied(
            f"This invitation is for {invitation.email}. Sign in with that email address."
        )
    with transaction.atomic():
        membership, created = Membership.objects.get_or_create(
            user=user,
            workspace=invitation.workspace,
            defaults={"role": invitation.role, "table_access": invitation.table_access},
        )
        invitation.accepted_at = timezone.now()
        invitation.accepted_by = user
        invitation.save(update_fields=["accepted_at", "accepted_by"])
        if created:
            record(
                invitation.workspace,
                "member_joined",
                f"{_name(user)} joined as {membership.role}",
                actor=user,
            )
    return membership


def change_member(
    membership: Membership, actor, actor_role: str, *, role=None, table_access=...
) -> Membership:
    if membership.role == Role.OWNER:
        raise PermissionDenied("The owner's role can't be changed.")
    if membership.role == Role.ADMIN and actor_role != Role.OWNER:
        raise PermissionDenied("Only the owner can change an admin.")
    new_role = role or membership.role
    if role is not None:
        _check_role_change(actor_role, role)
    access = membership.table_access if table_access is ... else table_access
    access = clean_access(membership.workspace, new_role, access)
    with transaction.atomic():
        membership.role = new_role
        membership.table_access = access
        membership.save(update_fields=["role", "table_access"])
        scope = "every table" if access is None else f"{len(access)} table(s)"
        record(
            membership.workspace,
            "member_changed",
            f"{_name(membership.user)} is now {new_role}, with {scope}",
            actor=actor,
            data={"role": new_role, "table_access": access},
        )
    return membership


def remove_member(membership: Membership, actor, actor_role: str) -> None:
    if membership.role == Role.OWNER:
        raise PermissionDenied("The owner can't be removed.")
    if membership.role == Role.ADMIN and actor_role != Role.OWNER:
        raise PermissionDenied("Only the owner can remove an admin.")
    with transaction.atomic():
        record(
            membership.workspace,
            "member_removed",
            f"Removed {_name(membership.user)}",
            actor=actor,
        )
        membership.delete()


def revoke(invitation: Invitation, actor) -> None:
    with transaction.atomic():
        record(
            invitation.workspace,
            "invite_revoked",
            f"Cancelled the invitation for {invitation.email}",
            actor=actor,
        )
        invitation.delete()
