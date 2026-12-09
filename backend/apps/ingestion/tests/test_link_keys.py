"""A link can name a record by its title or by a unique identifier (code, tag, number),
in any kind of business."""

import pytest

from apps.ai.proposal import Proposal, build_ssd
from apps.ingestion.pipeline import SourceInput, _source_sheet, map_and_collect
from apps.ingestion.profiling import DataRow, SheetData


def _sheet(name, headers, rows):
    return SheetData(
        name=name,
        header_row=1,
        headers=headers,
        rows=[DataRow(number=i + 2, cells=r) for i, r in enumerate(rows)],
    )


def _field(label, column, kind="text", **extra):
    return {
        "label": label,
        "kind": kind,
        "source_column": column,
        "required": False,
        "unique": False,
        "role": None,
        **extra,
    }


# (target sheet, its title column, its identifier column, linking sheet, link column)
DOMAINS = {
    "fashion": (
        (
            "Sewing_Machines",
            ["Brand", "Asset_Tag"],
            [["Juki", "BPSD-VI-01"], ["Juki", "BPSD-VI-02"]],
        ),
        (
            "Tailors",
            ["Full_Name", "Assigned_Machine_Tag"],
            [["Ada", "BPSD-VI-01"], ["Tunde", "BPSD-VI-02"]],
        ),
    ),
    "clinic": (
        (
            "Patients",
            ["Full name", "Patient No"],
            [["Chi Obi", "PT-1001"], ["Ibe Sule", "PT-1002"]],
        ),
        ("Visits", ["Reason", "Patient No"], [["Fever", "PT-1002"], ["Check-up", "PT-1001"]]),
    ),
    "logistics": (
        (
            "Trucks",
            ["Model", "Plate Number"],
            [["Hino 300", "LAG-123-XY"], ["Hino 300", "KJA-55-AB"]],
        ),
        (
            "Trips",
            ["Route", "Plate Number"],
            [["Lagos-Ibadan", "KJA-55-AB"], ["Lagos-Abuja", "LAG-123-XY"]],
        ),
    ),
}


@pytest.mark.parametrize("domain", sorted(DOMAINS))
def test_a_link_matches_the_target_by_its_identifier(domain):
    (t_sheet, t_headers, t_rows), (l_sheet, l_headers, l_rows) = DOMAINS[domain]
    target, linking = _sheet(t_sheet, t_headers, t_rows), _sheet(l_sheet, l_headers, l_rows)
    proposal = Proposal.model_validate(
        {
            "abstain": False,
            "business_summary": "A business.",
            "confidence": 0.9,
            "assumptions": [],
            "tables": [
                {
                    "label": t_sheet,
                    "source_file": "f.xlsx",
                    "source_sheet": t_sheet,
                    "one_record_per": "row",
                    "fields": [
                        _field(t_headers[0], t_headers[0], role="title"),
                        _field(t_headers[1], t_headers[1], unique=True),
                    ],
                },
                {
                    "label": l_sheet,
                    "source_file": "f.xlsx",
                    "source_sheet": l_sheet,
                    "one_record_per": "row",
                    "fields": [
                        _field(l_headers[0], l_headers[0], role="title"),
                        _field(l_headers[1], l_headers[1], kind="link", links_to=t_sheet),
                    ],
                },
            ],
        }
    )
    built = build_ssd(
        proposal,
        [_source_sheet("f.xlsx", target), _source_sheet("f.xlsx", linking)],
        currency="NGN",
    )
    ssd, result = map_and_collect(
        built.document, built.plan, [SourceInput(file="f.xlsx", sheets=[target, linking])]
    )
    assert not [i for i in result.items if i.kind == "orphan_link"]
    target_table, linking_table = ssd.tables[0], ssd.tables[1]
    link = next(f for f in linking_table.fields if f.type == "reference")
    ident = next(f for f in target_table.fields if f.unique and not f.generated)
    by_key = result.tables[target_table.id].records
    title = next(f for f in linking_table.fields if f.display_role == "title")
    for record in result.tables[linking_table.id].records.values():
        linked = by_key[record.links[link.id]]
        row = next(r for r in l_rows if r[0] == record.values[title.id])
        assert linked.values[ident.id] == row[1]


def test_links_both_ways_and_a_table_listed_before_its_target():
    """The fashion workbook's pattern: tailors name their machine, machines name their
    tailor (a loop), and items, listed first, name their lead tailor. Every link matches."""
    items = _sheet(
        "Items", ["Style_Code", "Lead_Tailor"], [["ST-1", "Ada Obi"], ["ST-2", "Tunde Bello"]]
    )
    tailors = _sheet(
        "Tailors", ["Full_Name", "Machine_Tag"], [["Ada Obi", "MC-01"], ["Tunde Bello", "MC-02"]]
    )
    machines = _sheet(
        "Machines",
        ["Asset_Tag", "Brand", "Assigned_Tailor"],
        [["MC-01", "Juki", "Ada Obi"], ["MC-02", "Juki", "Tunde Bello"]],
    )

    def table(label, sheet, fields):
        return {
            "label": label,
            "source_file": "f.xlsx",
            "source_sheet": sheet.name,
            "one_record_per": "row",
            "fields": fields,
        }

    proposal = Proposal.model_validate(
        {
            "abstain": False,
            "business_summary": "A fashion house.",
            "confidence": 0.9,
            "assumptions": [],
            "tables": [
                table(
                    "Items",
                    items,
                    [
                        _field("Style code", "Style_Code", role="title", unique=True),
                        _field("Lead tailor", "Lead_Tailor", kind="link", links_to="Tailors"),
                    ],
                ),
                table(
                    "Tailors",
                    tailors,
                    [
                        _field("Full name", "Full_Name", role="title"),
                        _field("Machine", "Machine_Tag", kind="link", links_to="Machines"),
                    ],
                ),
                table(
                    "Machines",
                    machines,
                    [
                        _field("Brand", "Brand", role="title"),
                        _field("Asset tag", "Asset_Tag", unique=True),
                        _field(
                            "Assigned tailor", "Assigned_Tailor", kind="link", links_to="Tailors"
                        ),
                    ],
                ),
            ],
        }
    )
    sheets = [items, tailors, machines]
    built = build_ssd(proposal, [_source_sheet("f.xlsx", s) for s in sheets], currency="NGN")
    ssd, result = map_and_collect(
        built.document, built.plan, [SourceInput(file="f.xlsx", sheets=sheets)]
    )
    assert not [i.message for i in result.items if i.kind == "orphan_link"]
    for t in ssd.tables:
        link_ids = {f.id for f in t.fields if f.type == "reference"}
        for record in result.tables[t.id].records.values():
            assert set(record.links) == link_ids, (t.label, record.values)
