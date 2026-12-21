"""Report ideas: questions asked again and again, and tables no report covers."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.ai.providers import FakeProvider, override_provider
from apps.ai.tests.test_ask import answer
from apps.changes import engine, reportideas
from apps.changes.models import AskedQuestion
from apps.ops.tasks import cleanup
from apps.reports.models import Report
from apps.storage.testing import PRODUCTS, SALES

pytestmark = pytest.mark.django_db


def ask(client, workspace, question):
    with override_provider(FakeProvider({"ask": answer()})):
        res = client.post(
            f"/api/workspaces/{workspace.id}/ask/", {"question": question}, format="json"
        )
    assert res.status_code == 200
    return res


def days_ago(n):
    return timezone.now() - timedelta(days=n)


def test_a_question_asked_on_three_days_becomes_a_report_idea(store, owner, workspace, client_for):
    client = client_for(owner)
    for i, question in enumerate(["How much did I sell this month?", "Sales this month?", "x"]):
        ask(client, workspace, question)
        AskedQuestion.objects.filter(question=question).update(created_at=days_ago(i * 2))
    assert AskedQuestion.objects.count() == 3
    asked = [i for i in reportideas.ideas(workspace) if i["source"] == "detector:asked"]
    assert len(asked) == 1
    op = asked[0]["operations"][0]
    # The question's date range becomes the report's period.
    assert op["date_field"] == {"field": "fld_sale_date"}
    assert op["default_period"] == "this_month"
    assert "where" not in op["query"]
    assert op["title"] == "Sales this month"

    proposal = engine.propose(workspace, **asked[0])
    assert proposal.kind == "report"
    assert proposal.impact["lines"][0].startswith("Adds a report, Sales this month")
    engine.approve(proposal, owner)
    report = Report.objects.get(workspace=workspace)
    assert report.default_period == "this_month" and report.schema_version >= 1

    # Saved now, so not suggested again; undo takes it away.
    assert not [i for i in reportideas.ideas(workspace) if i["source"] == "detector:asked"]
    proposal.refresh_from_db()
    engine.undo(proposal, owner)
    assert not Report.objects.filter(workspace=workspace).exists()


def test_one_day_of_asking_is_not_enough_and_old_questions_go(store, owner, workspace, client_for):
    client = client_for(owner)
    for _ in range(4):
        ask(client, workspace, "Sales this month?")
    assert not [i for i in reportideas.ideas(workspace) if i["source"] == "detector:asked"]
    AskedQuestion.objects.update(created_at=days_ago(91))
    assert cleanup()["old_ask_questions"] == 4


def test_tables_no_report_covers_get_one(store, owner, workspace, make_sale, make_product):
    products = [make_product() for _ in range(10)]
    for p in products:
        make_sale(product=p)
    found = {i["dedupe_key"]: i for i in reportideas.ideas(workspace)}
    assert f"report:table:{SALES}:month" in found
    assert f"report:field:{PRODUCTS}:fld_product_category" in found or any(
        k.startswith(f"report:table:{PRODUCTS}") for k in found
    )
    made = reportideas.suggest(workspace)
    assert len(made) == len(found)
    sales = next(p for p in made if p.dedupe_key == f"report:table:{SALES}:month")
    engine.approve(sales, owner)
    # Sales is covered now: its lists of choices no report groups by come next, once.
    keys = {i["dedupe_key"] for i in reportideas.ideas(workspace)}
    assert f"report:table:{SALES}:month" not in keys
    assert f"report:field:{SALES}:fld_sale_payment_status" in keys
    assert {p.source for p in reportideas.suggest(workspace)} == {"detector:uncovered"}
    assert reportideas.suggest(workspace) == []


def test_a_report_edited_since_is_not_undone(store, owner, workspace, make_sale, make_product):
    for _ in range(10):
        make_sale(product=make_product())
    idea = next(
        i for i in reportideas.ideas(workspace) if i["dedupe_key"] == f"report:table:{SALES}:month"
    )
    proposal = engine.propose(workspace, **idea)
    engine.approve(proposal, owner)
    proposal.refresh_from_db()
    report = Report.objects.get(workspace=workspace)
    Report.objects.filter(id=report.id).update(updated_at=timezone.now() + timedelta(minutes=1))
    assert engine.blockers(proposal) == [
        f"The report {report.title} was changed since; delete it from Reports instead."
    ]
