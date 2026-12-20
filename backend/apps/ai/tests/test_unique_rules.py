"""The AI's unique marks are checked against the owner's file (database integrity first)."""

import pytest

from apps.ai.proposal import Proposal, SourceSheet, build_ssd, looks_like_identifier
from apps.ingestion.pipeline import column_repeats
from apps.ingestion.profiling import DataRow, SheetData

HEADERS = ["Full_Name", "Atelier_Location", "Machine_Tag", "Staff_Email", "Role"]
ROWS = [
    ["Ada Obi", "Lekki Atelier", "SM-01", "ada@example.com", "Tailor"],
    ["Tunde Bello", "Lekki Atelier", "SM-02", "tunde@example.com", "Tailor"],
    ["Ngozi Eze", "Yaba Studio", "SM-03", "ngozi@example.com", "Cutter"],
    ["Musa Ali", "Yaba Studio", "SM-03", "musa@example.com", "Tailor"],
]


def _sheet(rows=ROWS):
    return SheetData(
        name="Tailors",
        header_row=1,
        headers=HEADERS,
        rows=[DataRow(number=i + 2, cells=r) for i, r in enumerate(rows)],
    )


def _build(unique: dict[str, bool], rows=ROWS):
    repeating, distinct = column_repeats(_sheet(rows))
    proposal = Proposal.model_validate(
        {
            "abstain": False,
            "business_summary": "A fashion house.",
            "confidence": 0.9,
            "assumptions": [],
            "tables": [
                {
                    "label": "Tailors",
                    "source_file": "ops.xlsx",
                    "source_sheet": "Tailors",
                    "one_record_per": "row",
                    "fields": [
                        {
                            "label": h.replace("_", " "),
                            "kind": "text",
                            "source_column": h,
                            "required": False,
                            "unique": unique.get(h, False),
                            "role": "title" if h == "Full_Name" else None,
                        }
                        for h in HEADERS
                    ],
                }
            ],
        }
    )
    source = SourceSheet("ops.xlsx", "Tailors", HEADERS, repeating, distinct)
    built = build_ssd(proposal, [source], currency="NGN")
    fields = {f["label"]: f["unique"] for f in built.document["tables"][0]["fields"]}
    return fields, built.assumptions


def test_identifier_names():
    for name in ("Asset_Tag", "Order No", "Lot_Number", "Style_Code", "Email", "SKU", "Phone"):
        assert looks_like_identifier(name), name
    for name in ("Atelier_Location", "Role", "Experience_Years", "Full_Name", "Hire_Date"):
        assert not looks_like_identifier(name), name


def test_a_shared_place_is_not_unique_even_if_the_ai_says_so():
    fields, assumptions = _build({"Atelier_Location": True, "Role": True})
    assert fields["Atelier Location"] is False and fields["Role"] is False
    assert sum("share the same" in a["message"] for a in assumptions) == 2


def test_a_repeating_identifier_keeps_its_rule_for_the_owner_to_decide():
    # SM-03 appears twice: a real data problem, so the rule stays and review asks.
    fields, assumptions = _build({"Machine_Tag": True})
    assert fields["Machine Tag"] is True
    assert not any("Machine Tag" in a.get("field", "") for a in assumptions)


def test_an_identifier_the_ai_missed_is_made_unique():
    fields, assumptions = _build({})
    assert fields["Staff Email"] is True  # all different, filled on every row
    assert fields["Machine Tag"] is False  # repeats, so not added
    assert any(a["field"] == "Staff Email" and "identifier" in a["message"] for a in assumptions)


def test_a_partly_empty_identifier_is_left_alone():
    rows = [r[:3] + [""] + r[4:] if i == 0 else r for i, r in enumerate(ROWS)]
    fields, _ = _build({}, rows)
    assert fields["Staff Email"] is False


# The same rules hold in any business: they rest on the file's values and on whether the
# column name reads as an identifier, never on the kind of business.
DOMAINS = {
    "logistics": (
        ["Waybill No", "Depot", "Driver", "Customer Email"],
        [
            ["WB-1", "Ikeja", "Sani", "a@example.com"],
            ["WB-2", "Ikeja", "Sani", "b@example.com"],
            ["WB-3", "Apapa", "Joy", "c@example.com"],
        ],
        {"Waybill No": True, "Depot": False, "Driver": False, "Customer Email": True},
    ),
    "restaurant": (
        ["Order Number", "Table", "Dish", "Waiter"],
        [
            ["1001", "T4", "Jollof rice", "Bisi"],
            ["1002", "T4", "Pepper soup", "Bisi"],
            ["1003", "T7", "Jollof rice", "Kola"],
        ],
        {"Order Number": True, "Table": False, "Dish": False, "Waiter": False},
    ),
    "clinic": (
        ["Patient ID", "Ward", "Blood group", "Phone"],
        [
            ["P1", "Maternity", "O+", "0801"],
            ["P2", "Maternity", "A+", "0802"],
            ["P3", "General", "O+", "0803"],
        ],
        {"Patient ID": True, "Ward": False, "Blood group": False, "Phone": True},
    ),
}


def _build_domain(headers, rows, unique):
    sheet = SheetData(
        name="Main",
        header_row=1,
        headers=headers,
        rows=[DataRow(number=i + 2, cells=r) for i, r in enumerate(rows)],
    )
    repeating, distinct = column_repeats(sheet)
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
                            "kind": "text",
                            "source_column": h,
                            "required": False,
                            "unique": unique,
                            "role": "title" if i == 0 else None,
                        }
                        for i, h in enumerate(headers)
                    ],
                }
            ],
        }
    )
    source = SourceSheet("f.xlsx", "Main", headers, repeating, distinct)
    built = build_ssd(proposal, [source], currency="NGN")
    return {f["label"]: f["unique"] for f in built.document["tables"][0]["fields"]}


@pytest.mark.parametrize("domain", sorted(DOMAINS))
@pytest.mark.parametrize("ai_says_unique", [True, False])
def test_unique_rules_in_any_business(domain, ai_says_unique):
    headers, rows, expected = DOMAINS[domain]
    assert _build_domain(headers, rows, ai_says_unique) == expected


def test_a_table_with_its_own_identifier_gets_no_record_number():
    fields, assumptions = _build({})  # Staff Email becomes unique: it identifies a tailor
    assert "Tailor ID" not in fields
    assert not any(a["kind"] == "record_number" for a in assumptions)


def test_a_table_with_nothing_unique_gets_a_record_number():
    rows = [r[:2] + ["SM-01", "same@example.com"] + r[4:] for r in ROWS]  # nothing distinct
    fields, assumptions = _build({}, rows)
    assert fields["Tailor ID"] is True
    (note,) = [a for a in assumptions if a["kind"] == "record_number"]
    assert "TLR-001, TLR-002" in note["message"]
