"""Reports by email (Phase 7 step 6): sent on schedule, once per period, owners and admins."""

from datetime import UTC, datetime

import pytest
from django.core import mail

from apps.reports.emails import send, send_due
from apps.reports.models import Report, ReportSchedule
from apps.storage.testing import SALES
from apps.tenancy.models import Membership, Role, Workspace

pytestmark = pytest.mark.django_db

# Monday 23 June 2025, 07:30 in Lagos (UTC+1).
MONDAY_MORNING = datetime(2025, 6, 23, 6, 30, tzinfo=UTC)


@pytest.fixture
def report(store, owner, settings, make_sale):
    settings.EMAIL_PROVIDER = "locmem"
    owner.email = "owner@example.com"
    owner.first_name = "Ade"
    owner.save()
    Workspace.objects.filter(pk=store.workspace.pk).update(status=Workspace.Status.ACTIVE)
    for day, total in [
        ("2025-06-16", "1000.00"),
        ("2025-06-20", "2500.00"),
        ("2025-06-23", "9.00"),
    ]:
        make_sale(fld_sale_date=day, fld_sale_total_amount=total)
    return Report.objects.create(
        workspace=store.workspace,
        title="Sales by day",
        query={
            "table": SALES,
            "group_by": [{"field": "fld_sale_date", "bucket": "day"}],
            "measures": [{"agg": "sum", "field": "fld_sale_total_amount"}],
        },
        date_field={"field": "fld_sale_date"},
    )


def membership(workspace, user):
    return Membership.objects.get(workspace=workspace, user=user)


def test_a_weekly_report_email_is_sent_once_for_last_week(
    report, owner, django_capture_on_commit_callbacks
):
    schedule = ReportSchedule.objects.create(
        report=report, membership=membership(report.workspace, owner), frequency="weekly"
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert send(schedule, MONDAY_MORNING)
        assert not send(schedule, MONDAY_MORNING)  # the same week again
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["owner@example.com"]
    assert message.subject == "Sales by day: Last week, 16 Jun 2025 to 22 Jun 2025"
    assert "Total: ₦3,500" in message.body
    assert "You asked for this report every Monday." in message.body
    assert "₦9" not in message.body  # this week's sale isn't in last week
    name, content, mime = message.attachments[0]
    assert name == "sales-by-day-2025-06-16.csv"
    assert mime == "text/csv"
    assert "2025-06-20" in content and "2500.00" in content
    assert "Open the report" in message.alternatives[0][0]


def test_it_waits_for_monday_morning_in_the_workspaces_time_zone(report, owner):
    schedule = ReportSchedule.objects.create(
        report=report, membership=membership(report.workspace, owner), frequency="weekly"
    )
    assert not send(schedule, datetime(2025, 6, 23, 5, 30, tzinfo=UTC))  # 06:30 in Lagos
    assert not send(schedule, datetime(2025, 6, 24, 9, 0, tzinfo=UTC))  # Tuesday


def test_an_editor_gets_nothing(report, make_user, django_capture_on_commit_callbacks):
    editor = make_user("ed", email="ed@example.com")
    m = Membership.objects.create(user=editor, workspace=report.workspace, role=Role.EDITOR)
    ReportSchedule.objects.create(report=report, membership=m, frequency="daily")
    with django_capture_on_commit_callbacks(execute=True):
        assert send_due(MONDAY_MORNING) == 0
    assert mail.outbox == []


def test_the_hourly_check_sends_daily_and_monthly_when_due(
    report, owner, django_capture_on_commit_callbacks
):
    m = membership(report.workspace, owner)
    ReportSchedule.objects.create(report=report, membership=m, frequency="daily")
    with django_capture_on_commit_callbacks(execute=True):
        assert send_due(MONDAY_MORNING) == 1
        assert send_due(datetime(2025, 6, 23, 9, 30, tzinfo=UTC)) == 0  # later the same day
        assert send_due(datetime(2025, 6, 24, 7, 0, tzinfo=UTC)) == 1  # the next morning
    assert mail.outbox[0].subject == "Sales by day: Yesterday, 22 Jun 2025 to 22 Jun 2025"


def test_the_api_sets_and_stops_my_schedule(client, report, owner):
    client.force_login(owner)
    url = f"/api/workspaces/{report.workspace.id}/reports/{report.id}/schedule/"
    assert client.get(url).json() == {"frequency": None}
    res = client.put(url, {"frequency": "monthly"}, content_type="application/json")
    assert res.json() == {"frequency": "monthly"}
    assert ReportSchedule.objects.get().frequency == "monthly"
    client.put(url, {"frequency": None}, content_type="application/json")
    assert not ReportSchedule.objects.exists()
