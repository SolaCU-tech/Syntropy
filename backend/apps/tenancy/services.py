from django.db import IntegrityError, transaction
from django.utils.text import slugify

from .models import Membership, Organization, Role, Workspace

MAX_SLUG_TRIES = 5


def free_slug(name: str) -> str:
    """The web address for a new workspace: its name, then "-2", "-3" when that is taken (the
    same business set up again, or another with the same name; deleted ones count)."""
    base = slugify(name)[:50].strip("-") or "workspace"
    taken = set(Workspace.objects.filter(slug__startswith=base).values_list("slug", flat=True))
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _create_with_free_slug(organization: Organization, name: str) -> Workspace:
    for attempt in range(1, MAX_SLUG_TRIES + 1):
        try:
            with transaction.atomic():
                return Workspace.objects.create(
                    organization=organization, name=name, slug=free_slug(name)
                )
        except IntegrityError:
            # Someone took that address at the same moment: pick the next one.
            if attempt == MAX_SLUG_TRIES:
                raise
    raise AssertionError("unreachable")


@transaction.atomic
def create_workspace(user, name: str, organization_name: str | None = None) -> Workspace:
    """Create a workspace in a new organization, with ``user`` as its owner."""
    organization = Organization.objects.create(name=organization_name or name, created_by=user)
    workspace = _create_with_free_slug(organization, name)
    Membership.objects.create(user=user, workspace=workspace, role=Role.OWNER)
    return workspace
