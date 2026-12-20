"""Mapping, reconciliation and review items, run on evaluation cases with gold proposals."""

import copy

import pytest

from apps.ai.client import UsageSink
from apps.ai.evaluation.runner import case_business, case_sources, load_cases
from apps.ai.providers import FakeProvider, override_provider
from apps.ingestion.mapping import MUST
from apps.ingestion.pipeline import map_and_collect, propose_and_check


def design_for(slug: str, proposal_patch=None):
    case = load_cases([slug])[0]
    proposal = copy.deepcopy(case["gold_proposal"])
    if proposal_patch:
        proposal_patch(proposal)
    sources = case_sources(case)
    with override_provider(FakeProvider({"proposal": proposal})):
        design = propose_and_check(case_business(case), sources, UsageSink())
    assert design.status == "ready", design.reason
    return design, sources


def run(design, sources, decisions=None):
    ssd, result = map_and_collect(design.document, design.plan, sources, decisions)
    return ssd, result


def items_of(result, kind):
    return [i for i in result.items if i.kind == kind]


def open_items(result, kind):
    """Items with no applied decision. Decided items stay listed, marked settled."""
    return [i for i in items_of(result, kind) if not i.settled]


def table_id(design, label):
    return next(t["id"] for t in design.document["tables"] if t["label"] == label)


def field_id(design, table_label, field_label):
    table = next(t for t in design.document["tables"] if t["label"] == table_label)
    return next(f["id"] for f in table["fields"] if f["label"] == field_label)


def test_denormalized_sheet_splits_and_links():
    design, sources = design_for("01")
    ssd, result = run(design, sources)
    sales, customers = table_id(design, "Sales"), table_id(design, "Customers")
    assert result.counts()[sales] == 12
    assert result.counts()[customers] == 4
    customer_field = field_id(design, "Sales", "Customer")
    first = next(iter(result.tables[sales].records.values()))
    assert first.links[customer_field] in result.tables[customers].records
    assert first.values[field_id(design, "Sales", "Date")] == "2024-01-13"
    assert first.values[field_id(design, "Sales", "Amount")] == "3000.00"
    assert first.values[field_id(design, "Sales", "Payment")] == "paid"
    total = next(r for r in result.reconciliation if r["kind"] == "total")
    assert total["matches"] and total["imported"] == "71400.00"
    assert not [i for i in result.items if i.severity == MUST]


def test_ambiguous_dates_are_asked_once_per_column_and_the_answer_applies():
    design, sources = design_for("02")
    _ssd, result = run(design, sources)
    [item] = items_of(result, "ambiguous_date")
    assert "3 April 2024 or 4 March 2024" in item.message
    date_field = field_id(design, "Expenses", "Date")
    expenses = table_id(design, "Expenses")
    first = next(iter(result.tables[expenses].records.values()))
    assert first.values[date_field] == "2024-04-03"  # tentative default: day first

    _ssd, decided = run(design, sources, {item.fingerprint: {"choice": "month_first"}})
    assert not open_items(decided, "ambiguous_date")
    assert items_of(decided, "ambiguous_date")[0].settled  # still listed, as decided
    first = next(iter(decided.tables[expenses].records.values()))
    assert first.values[date_field] == "2024-03-04"


def test_money_suggestions_unreadable_values_and_reconciliation():
    design, sources = design_for("03")
    _ssd, result = run(design, sources)
    unreadable = items_of(result, "unreadable_value")
    suggested = next(i for i in unreadable if i.payload.get("suggestion"))
    unknown = next(i for i in unreadable if not i.payload.get("suggestion"))
    assert "₦1,200.00" in suggested.message
    assert "use_suggestion" in suggested.choices
    [mismatch] = items_of(result, "reconciliation_mismatch")
    assert "₦9,200.00" in mismatch.message

    decisions = {
        suggested.fingerprint: {"choice": "use_suggestion"},
        unknown.fingerprint: {"choice": "value", "value": "₦1,000"},
    }
    _ssd, fixed = run(design, sources, decisions)
    assert not open_items(fixed, "unreadable_value")
    assert not items_of(fixed, "reconciliation_mismatch")  # the owner's fixes count
    total = next(r for r in fixed.reconciliation if r["kind"] == "total")
    assert total["imported"] == "11400.00" and total["matches"]
    assert total["corrected_by_owner"] == 1

    # An invalid typed value keeps the item open with an error.
    _ssd, still = run(design, sources, {unknown.fingerprint: {"choice": "value", "value": "lots"}})
    again = next(
        i for i in items_of(still, "unreadable_value") if i.fingerprint == unknown.fingerprint
    )
    assert again.payload["error"]


def test_skipping_a_row_is_counted_as_the_owners_choice():
    design, sources = design_for("03")
    _ssd, result = run(design, sources)
    unknown = next(
        i for i in items_of(result, "unreadable_value") if not i.payload.get("suggestion")
    )
    _ssd, skipped = run(design, sources, {unknown.fingerprint: {"choice": "skip_row"}})
    count = next(r for r in skipped.reconciliation if r["kind"] == "count")
    assert count["imported"] == 6 and count["skipped_by_owner"] == 1 and count["matches"]


def test_possible_duplicates_are_never_merged_silently():
    design, sources = design_for("04")
    customers = table_id(design, "Customers")
    _ssd, result = run(design, sources)
    groups = items_of(result, "possible_duplicate")
    assert len(groups) == 2
    assert result.counts()[customers] == 7
    ade = next(g for g in groups if "Adebayo" in g.payload["names"])

    _ssd, merged = run(design, sources, {ade.fingerprint: {"choice": "merge"}})
    assert merged.counts()[customers] == 5
    sales = table_id(design, "Credit sales")
    link = field_id(design, "Credit sales", "Customer")
    targets = {r.links[link] for r in merged.tables[sales].records.values()}
    assert len(targets) == 5  # every sale now points at a record that exists
    assert targets <= set(merged.tables[customers].records)

    _ssd, kept = run(design, sources, {ade.fingerprint: {"choice": "keep"}})
    assert kept.counts()[customers] == 7
    assert len(open_items(kept, "possible_duplicate")) == 1


def test_totals_row_is_checked_and_can_be_undone():
    design, sources = design_for("05")
    _ssd, result = run(design, sources)
    [mismatch] = items_of(result, "reconciliation_mismatch")
    assert "₦28,500.00" in mismatch.message and "₦27,500.00" in mismatch.message
    [totals] = items_of(result, "totals_row")
    assert totals.undoable and totals.severity != MUST
    sales = table_id(design, "Sales")
    assert result.counts()[sales] == 6

    _ssd, undone = run(design, sources, {totals.fingerprint: {"choice": "undo"}})
    assert undone.counts()[sales] == 7  # the row is imported as data now
    _ssd, accepted = run(design, sources, {mismatch.fingerprint: {"choice": "accept"}})
    assert not open_items(accepted, "reconciliation_mismatch")


def test_orphan_links_and_unknown_options():
    design, sources = design_for("06")
    status = next(
        f for t in design.document["tables"] for f in t["fields"] if f["label"] == "Status"
    )
    # Every value in the file is a choice; a choice taken out later is asked about.
    assert [o["label"] for o in status["options"]][-1] == "Returned"
    status["options"] = [o for o in status["options"] if o["label"] != "Returned"]
    _ssd, result = run(design, sources)
    [orphan] = items_of(result, "orphan_link")
    [unknown] = items_of(result, "unknown_option")
    assert orphan.payload["value"] == "Tunde Bakare"
    assert unknown.payload["value"] == "Returned"
    customers = table_id(design, "Customers")
    assert result.counts()[customers] == 4

    decisions = {
        orphan.fingerprint: {"choice": "add_record"},
        unknown.fingerprint: {"choice": "use_option", "option": "cancelled"},
    }
    _ssd, fixed = run(design, sources, decisions)
    assert fixed.counts()[customers] == 5
    assert not open_items(fixed, "orphan_link") and not open_items(fixed, "unknown_option")


def test_no_record_is_offered_that_would_stop_the_import():
    """A record made from a name alone can't fill the table's other required fields (ApexHaul
    live run: a truck tag no fleet vehicle has, in a table where Make is required)."""

    def phone_required(proposal):
        customers = next(t for t in proposal["tables"] if t["label"] == "Customers")
        next(f for f in customers["fields"] if f["label"] == "Phone")["required"] = True

    design, sources = design_for("06", phone_required)
    _ssd, result = run(design, sources)
    [orphan] = items_of(result, "orphan_link")
    # The link is required, so the row can only be left out; nothing is made up.
    assert orphan.choices == ["skip_row"]


def test_no_files_gives_empty_tables():
    design, sources = design_for("07")
    _ssd, result = run(design, sources)
    assert set(result.counts().values()) == {0}
    assert result.items == []


@pytest.mark.parametrize("slug", ["01", "05", "08"])
def test_runs_are_deterministic(slug):
    design, sources = design_for(slug)
    _a, first = run(design, sources)
    _b, second = run(design, sources)
    assert [i.fingerprint for i in first.items] == [i.fingerprint for i in second.items]
    assert first.counts() == second.counts()
