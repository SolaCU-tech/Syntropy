"""Receipts and their items (ADR-31), in any business."""

import copy

import pytest

from apps.ai.evaluation.runner import load_cases, run_case
from apps.schema_registry.ssd import SSDValidationError, parse_ssd


def test_an_order_holds_many_items_and_its_number_is_unique():
    case = load_cases(["11"])[0]
    result = run_case(case, "gold")
    assert result.status == "ready", result.reason
    assert result.scores["relationships"] == 1.0, result.notes


def test_a_customer_split_by_name_is_not_a_receipt():
    # Case 01: Sales link to Customers split from the same sheet by name, not by a number.
    result = run_case(load_cases(["01"])[0], "gold")
    assert result.scores["relationships"] == 1.0, result.notes


def test_without_a_product_link_rows_are_not_lines():
    case = copy.deepcopy(load_cases(["11"])[0])
    items = next(t for t in case["gold_proposal"]["tables"] if t["label"] == "Order items")
    items["fields"] = [f for f in items["fields"] if f["label"] != "Product"]
    result = run_case(case, "gold")
    assert any("Order items -> Orders: lines False" in n for n in result.notes)


@pytest.mark.parametrize("change", [{"optional": True}, {"on_delete": "restrict"}])
def test_the_ssd_checks_a_lines_link(change):
    case = load_cases(["11"])[0]
    from apps.ai.evaluation.runner import case_sources
    from apps.ai.proposal import Proposal, build_ssd
    from apps.ingestion.pipeline import _source_sheet

    sources = case_sources(case)
    built = build_ssd(
        Proposal.model_validate(case["gold_proposal"]),
        [_source_sheet(s.file, sh) for s in sources for sh in s.sheets],
        currency="NGN",
    )
    doc = copy.deepcopy(built.document)
    rel = next(r for r in doc["relationships"] if r.get("lines"))
    rel.update(change)
    with pytest.raises(SSDValidationError):
        parse_ssd(doc)
