"""The weekly digest: last week's numbers by email, Monday mornings, once a week."""

from datetime import UTC, date, datetime

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from apps.notifications.digest import build, due, last_week, send_digest, week_label
from apps.notifications.models import DigestLog
from apps.ops.tasks import send_due_digests
from apps.storage.testing import CUSTOMERS, PRODUCTS, SALES, customer_values, product_values
from apps.tenancy.models import Membership, Role, Workspace

pytestmark = pytest.mark.django_db

MONDAY = date(2025, 6, 23)


@pytest.fixture
def shop(store, owner, settings, django_capture_on_commit_callbacks):
    settings.EMAIL_PROVIDER = "locmem"
    owner.email = "owner@example.com"
    owner.first_name = "Ade"
    owner.save()
    Workspace.objects.filter(pk=store.workspace.pk).update(status=Workspace.Status.ACTIVE)
    customers = [store.create(CUSTOMERS, customer_values(i), actor=owner) for i in range(2)]
    product = store.create(
        PRODUCTS,
        {**product_values(0), "fld_product_stock_quantity": 1, "fld_product_reorder_level": 5},
        actor=owner,
    )

    def sale(day, amount, paid, customer=0):
        status = "paid" if paid == amount else "part_paid" if paid else "unpaid"
        store.create(
            SALES,
            {
                "fld_sale_date": day.isoformat(),
                "fld_sale_customer": str(customers[customer].id),
                "fld_sale_product": str(product.id),
                "fld_sale_quantity": 1,
                "fld_sale_unit_price": f"{amount}.00",
                "fld_sale_total_amount": f"{amount}.00",
                "fld_sale_amount_paid": f"{paid}.00",
                "fld_sale_payment_status": status,
            },
            actor=owner,
        )

    sale(date(2025, 6, 17), 10000, 10000)  # last week
    sale(date(2025, 6, 19), 5000, 2000, customer=1)  # last week, owes 3,000
    sale(date(2025, 6, 10), 12000, 12000)  # the week before
    sale(date(2025, 6, 23), 9999, 9999)  # this week: not counted
    return store.workspace


def test_last_week_is_monday_to_sunday():
    assert last_week(MONDAY) == (date(2025, 6, 16), date(2025, 6, 23))
    assert last_week(date(2025, 6, 29)) == (date(2025, 6, 16), date(2025, 6, 23))
    assert week_label(date(2025, 6, 16)) == "16–22 Jun 2025"
    assert week_label(date(2025, 6, 30)) == "30 Jun – 6 Jul 2025"


def test_the_digest_has_last_weeks_numbers(shop):
    content = build(shop, MONDAY)
    (sales,) = content["totals"]
    assert (sales.total, sales.previous, sales.change, sales.count) == (
        "₦15,000",
        "₦12,000",
        "up 25% on",
        2,
    )
    assert content["owed"]["total"] == "₦3,000"
    assert content["low"]["count"] == 1


def test_owners_and_admins_get_it_once_a_week(
    shop, owner, make_user, django_capture_on_commit_callbacks
):
    admin = make_user("admin", email="admin@example.com")
    Membership.objects.create(user=admin, workspace=shop, role=Role.ADMIN)
    editor = make_user("editor", email="editor@example.com")
    Membership.objects.create(user=editor, workspace=shop, role=Role.EDITOR)
    quiet = make_user("quiet", email="quiet@example.com")
    Membership.objects.create(user=quiet, workspace=shop, role=Role.ADMIN, weekly_digest=False)

    with django_capture_on_commit_callbacks(execute=True):
        assert send_digest(shop, MONDAY) == 2
        assert send_digest(shop, MONDAY) == 0  # the same week again
    assert sorted(m.to[0] for m in mail.outbox) == ["admin@example.com", "owner@example.com"]
    message = next(m for m in mail.outbox if m.to == ["owner@example.com"])
    assert message.subject == "Ade's Provisions: your week, 16–22 Jun 2025"
    assert "Sales: ₦15,000 from 2 records, up 25% on the week before (₦12,000)." in message.body
    assert "Owed to you: ₦3,000" in message.body
    assert "Hello Ade" in message.body
    html = message.alternatives[0][0]
    assert "₦15,000" in html and "Turn it off in Settings" in html
    assert DigestLog.objects.count() == 2


def test_a_quiet_week_sends_nothing(store, owner, django_capture_on_commit_callbacks):
    owner.email = "owner@example.com"
    owner.save()
    with django_capture_on_commit_callbacks(execute=True):
        assert send_digest(store.workspace, MONDAY) == 0
    assert mail.outbox == []


def test_it_is_due_on_monday_morning_in_the_workspaces_time_zone(shop):
    # 06:30 UTC on Monday is 07:30 in Lagos.
    assert due(shop, datetime(2025, 6, 23, 6, 30, tzinfo=UTC))
    assert not due(shop, datetime(2025, 6, 23, 5, 30, tzinfo=UTC))  # 06:30 in Lagos
    assert not due(shop, datetime(2025, 6, 24, 9, 0, tzinfo=UTC))  # Tuesday


def test_the_hourly_check_sends_when_due(shop, django_capture_on_commit_callbacks):
    from unittest import mock

    with (
        mock.patch("apps.notifications.digest.due", return_value=True),
        mock.patch("apps.insights.services.workspace_today", return_value=MONDAY),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert send_due_digests() == 1
    assert len(mail.outbox) == 1


def test_members_turn_it_off_in_settings(shop, owner, client_for, add_member):
    client = client_for(owner)
    url = reverse("my-settings", kwargs={"workspace_id": shop.id})
    assert client.get(url).json() == {"weekly_digest": True, "digest_available": True}
    assert (
        client.patch(url, {"weekly_digest": False}, format="json").json()["weekly_digest"] is False
    )
    assert not Membership.objects.get(user=owner, workspace=shop).weekly_digest
    editor = add_member(Role.EDITOR)
    assert client_for(editor).get(url).json()["digest_available"] is False


def test_send_digest_command(shop, django_capture_on_commit_callbacks):
    with (
        override_settings(DEBUG=True),
        django_capture_on_commit_callbacks(execute=True),
    ):
        call_command("send_digest", shop.name, "--today", MONDAY.isoformat())
        call_command("send_digest", shop.name, "--today", MONDAY.isoformat())  # again
    assert len(mail.outbox) == 2
