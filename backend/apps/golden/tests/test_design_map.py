"""Matching the design expected.json was written for onto another design, by sheet and
column (no database)."""

import json
from pathlib import Path

from apps.golden.checks import design_map
from apps.golden.harness import load_case


def _live():
    path = Path(__file__).parent / "data" / "live" / "apexhaul-2026-12-13" / "proposal.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_tables_and_fields_matched_by_source():
    names = design_map(load_case("apexhaul").proposal, _live())
    assert names.table("Waybills") == "Freight Waybills"
    assert names.table("Corridors") == "Freight Corridors"
    assert names.table("Credit sales") == "Credit Sales"
    assert names.field("Waybills", "Client") == "Client Name"
    assert names.field("Waybills", "Balance due") == "Balance Due"
    # Names the map doesn't know are kept as they are.
    assert names.table("Drivers") == "Drivers"
    assert names.field("Waybills", "Nothing like it") == "Nothing like it"


def test_same_sheet_read_two_ways_prefers_the_same_way():
    reference = {
        "tables": [
            {"label": "Sales", "source_sheet": "Log", "one_record_per": "distinct_title"},
            {"label": "Items", "source_sheet": "Log", "one_record_per": "row"},
        ]
    }
    actual = {
        "tables": [
            {"label": "Sale lines", "source_sheet": "Log", "one_record_per": "row"},
            {"label": "Receipts", "source_sheet": "Log", "one_record_per": "distinct_title"},
        ]
    }
    names = design_map(reference, actual)
    assert names.table("Sales") == "Receipts"
    assert names.table("Items") == "Sale lines"
