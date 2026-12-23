"""One web address per workspace.

The slug was unique only within an organization, and every workspace gets an organization of
its own, so two businesses with one name shared an address and only the first could be opened.
Repeats get "-2", "-3" and so on; a business in use keeps the plain address before one still
being set up, and before a deleted one.
"""

from django.db import migrations, models

IN_USE_FIRST = {"active": 0, "setup": 1, "archived": 2}


def give_each_its_own(apps, schema_editor):
    Workspace = apps.get_model("tenancy", "Workspace")
    Notification = apps.get_model("notifications", "Notification")
    found = list(Workspace.objects.values_list("id", "slug", "status", "created_at"))
    found.sort(key=lambda w: (IN_USE_FIRST.get(w[2], 9), w[3]))
    taken = {slug for _id, slug, _status, _created in found}
    kept = set()
    for workspace_id, slug, _status, _created in found:
        if slug not in kept:
            kept.add(slug)
            continue
        n = 2
        while f"{slug[:50]}-{n}" in taken:
            n += 1
        new = f"{slug[:50]}-{n}"
        taken.add(new)
        kept.add(new)
        Workspace.objects.filter(pk=workspace_id).update(slug=new)
        # Its notifications still lead to it.
        old_path = f"/w/{slug}/"
        for notification in Notification.objects.filter(
            workspace_id=workspace_id, link__startswith=old_path
        ):
            notification.link = f"/w/{new}/{notification.link.removeprefix(old_path)}"
            notification.save(update_fields=["link"])


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0006_weekly_digest"),
        ("notifications", "0002_notification"),
    ]

    operations = [
        migrations.RunPython(give_each_its_own, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="workspace", name="workspace_slug_unique_in_org"),
        migrations.AddConstraint(
            model_name="workspace",
            constraint=models.UniqueConstraint(fields=["slug"], name="workspace_slug_unique"),
        ),
        migrations.AlterModelOptions(
            name="workspace", options={"ordering": ["name", "created_at"]}
        ),
    ]
