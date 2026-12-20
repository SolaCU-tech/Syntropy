"""Rows sharing a name that differ (ADR-35): one record per name plus one per row."""

from apps.ai.proposal import Proposal, SourceSheet, build_ssd

HEADERS = ["Client", "Email", "City", "Limit"]
ROWS = [
    ["Acme Ltd", "a@acme.test", "Lagos", "100"],
    ["Acme Ltd", "a@acme.test", "Abuja", "200"],
    ["Bolt Co", "b@bolt.test", "Kano", "50"],
    ["Bolt Co", "b@bolt.test", "Kano", "75"],
    ["Core Plc", "c@core.test", "Jos", "10"],
]
SHEET = SourceSheet(file="book.xlsx", sheet="Clients", headers=HEADERS, rows=ROWS)
SALES = SourceSheet(
    file="book.xlsx",
    sheet="Sales",
    headers=["Ref", "Client", "Amount"],
    rows=[["S1", "Acme Ltd", "5"], ["S2", "Bolt Co", "6"]],
)


def _field(label, kind="text", **kw):
    return {"label": label, "kind": kind, "source_column": kw.pop("col", label), **kw}


def _clients(mode="distinct_title", label="Clients", fields=None):
    return {
        "label": label,
        "source_file": "book.xlsx",
        "source_sheet": "Clients",
        "one_record_per": mode,
        "fields": fields
        or [
            _field("Client", role="title", unique=True, required=True),
            _field("Email"),
            _field("City"),
            _field("Limit", "money"),
        ],
    }


SALES_TABLE = {
    "label": "Sales",
    "source_file": "book.xlsx",
    "source_sheet": "Sales",
    "fields": [
        _field("Ref", role="title", unique=True, required=True),
        _field("Client", "link", links_to="Clients"),
        _field("Amount", "money"),
    ],
}


def _build(tables):
    return build_ssd(Proposal(tables=tables), [SHEET, SALES], currency="NGN")


def _labels(built):
    return {t["label"]: [f["label"] for f in t["fields"]] for t in built.document["tables"]}


def test_a_name_table_alone_is_split_and_sales_link_to_the_name():
    built = _build([_clients(), SALES_TABLE])
    tables = _labels(built)
    assert tables["Clients"] == ["Client", "Email"]
    # A record number too: nothing on a row is different for every row.
    assert {"Client", "City", "Limit"} <= set(tables["Client entries"])
    ids = {t["label"]: t["id"] for t in built.document["tables"]}
    assert built.plan[ids["Clients"]]["one_record_per"] == "distinct_title"
    assert built.plan[ids["Client entries"]]["one_record_per"] == "row"
    targets = {(r["from_table"], r["to_table"]) for r in built.document["relationships"]}
    assert (ids["Sales"], ids["Clients"]) in targets
    assert (ids["Client entries"], ids["Clients"]) in targets
    assert any(a["kind"] == "split_by_name" for a in built.assumptions)


def test_the_ais_own_split_is_kept_as_it_is():
    name = _clients(fields=[_field("Client", role="title", unique=True), _field("Email")])
    rows = _clients(
        "row",
        "Client branches",
        [
            _field("Client", "link", col="Client", links_to="Clients", required=True),
            _field("City"),
            _field("Limit", "money"),
        ],
    )
    built = _build([name, rows, SALES_TABLE])
    assert set(_labels(built)) == {"Clients", "Client branches", "Sales"}
    assert not any(a["kind"] == "split_by_name" for a in built.assumptions)


def test_names_whose_rows_agree_stay_one_table():
    same = SourceSheet(
        file="book.xlsx",
        sheet="Clients",
        headers=HEADERS,
        rows=[r for r in ROWS if r[0] == "Core Plc"] * 2,
    )
    built = build_ssd(Proposal(tables=[_clients()]), [same], currency="NGN")
    assert set(_labels(built)) == {"Clients"}


def test_a_date_or_amount_is_never_unique():
    """Sola's 20 Dec live run marked dispatch and hire dates unique (no two in the file
    matched): two trips can still leave on one day."""
    table = {
        "label": "Trips",
        "source_file": "book.xlsx",
        "source_sheet": "Sales",
        "fields": [
            _field("Ref", role="title", unique=True, required=True),
            _field("Amount", "money", unique=True),
        ],
    }
    built = build_ssd(Proposal(tables=[table]), [SALES], currency="NGN")
    fields = {f["label"]: f for f in built.document["tables"][0]["fields"]}
    assert fields["Ref"]["unique"] is True
    assert not fields["Amount"].get("unique")
    assert any(a.get("field") == "Amount" for a in built.assumptions)
