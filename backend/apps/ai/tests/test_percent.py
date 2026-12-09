"""Percent columns kept as fractions (0.0133 = 1.33%) are shown as percents, any business."""

import pytest

from apps.ai.proposal import Proposal, SourceSheet, build_ssd
from apps.ingestion.pipeline import fraction_columns
from apps.ingestion.profiling import DataRow, SheetData
from apps.schema_registry.ssd import SSDValidationError, parse_ssd

HEADERS = [
    "Name",
    "Defect_Rate_Pct",
    "Margin %",
    "Discount Percent",
    "ROAS",
    "Hourly_Rate",
    "Share_Pct",
]
ROWS = [
    ["A", "0.013333333333333334", "0.69", "0.1", "4.42", "13500", "45"],
    ["B", "0.02", "0.5", "0", "3.1", "9000", "30"],
]


def _build():
    sheet = SheetData(
        name="Main",
        header_row=1,
        headers=HEADERS,
        rows=[DataRow(number=i + 2, cells=r) for i, r in enumerate(ROWS)],
    )
    source = SourceSheet("f.xlsx", "Main", HEADERS, fractions=fraction_columns(sheet))
    proposal = Proposal.model_validate(
        {
            "abstain": False,
            "business_summary": "A business.",
            "confidence": 0.9,
            "assumptions": [],
            "tables": [
                {
                    "label": "Records",
                    "source_file": "f.xlsx",
                    "source_sheet": "Main",
                    "one_record_per": "row",
                    "fields": [
                        {
                            "label": h,
                            "kind": "text" if h == "Name" else "decimal",
                            "source_column": h,
                            "required": False,
                            "unique": h == "Name",
                            "role": "title" if h == "Name" else None,
                        }
                        for h in HEADERS
                    ],
                }
            ],
        }
    )
    built = build_ssd(proposal, [source], currency="NGN")
    parse_ssd(built.document)
    return {f["label"]: f.get("display_format") for f in built.document["tables"][0]["fields"]}


def test_percent_columns_are_detected_by_name_and_values():
    formats = _build()
    assert formats["Defect_Rate_Pct"] == "percent"
    assert formats["Margin %"] == "percent"
    assert formats["Discount Percent"] == "percent"
    # Not named as a percent, or not fractions (45 meaning 45%): shown as plain numbers.
    assert formats["ROAS"] is None
    assert formats["Hourly_Rate"] is None
    assert formats["Share_Pct"] is None


def test_only_a_decimal_can_show_as_a_percent():
    doc = {
        "spec_version": "1.0",
        "tables": [
            {
                "id": "tbl_a",
                "key": "a",
                "label": "A",
                "fields": [
                    {
                        "id": "fld_a",
                        "key": "a",
                        "label": "A",
                        "type": "integer",
                        "display_format": "percent",
                    }
                ],
            }
        ],
        "relationships": [],
        "source_mappings": [],
    }
    with pytest.raises(SSDValidationError):
        parse_ssd(doc)
