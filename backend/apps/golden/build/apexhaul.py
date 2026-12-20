"""ApexHaul: a haulage company's waybills (Sola's workbook, values only, no formulas).

No formula anywhere, so the worked-out columns come from the AI's reasoning, checked against
the rows. Balance due is Net freight revenue − Amount paid on every waybill except the three
cancelled ones, which hold 0: the review should take that as the rule's exception ("0 when
Waybill status is Cancelled") instead of asking about 3 rows that don't match.

Clients and Credit sales test questions across tables (ADR-33). Clients repeats a company's
name on each of its branches (80 rows, 54 names), and Credit sales names the client as text,
so "which clients have never used credit?" matches by name: every branch of a company that
used credit counts as having used it.

python -m apps.golden.build.apexhaul
"""

from decimal import Decimal
from pathlib import Path

from .expect import write_case
from .kit import CASES, draft_table, key, link, money, proposal, sheet_rows, title, total

SLUG = "apexhaul"
FILE = "ApexHaul_Logistics_Haulage_Operations.xlsx"
TODAY = "2026-12-10"


def design(src: Path) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, sheet_rows(src, sheet), overrides, **kw)

    return proposal(
        "A haulage company moving freight along road corridors for corporate clients, "
        "billed per load on waybills, paid upfront or on credit.",
        [
            t(
                "Corridors",
                "Freight_Corridors",
                {
                    "Corridor_Code": key(label="Corridor code"),
                    "Corridor_Name": title(label="Corridor name", unique=True),
                    "Year": {"kind": "integer"},
                    "Primary_Freight_Profile": {"kind": "text"},
                    "Corridor_Lead": {"kind": "text"},
                },
                icon="route",
            ),
            t(
                "Waybills",
                "Freight_Waybills",
                {
                    "Waybill_Number": key(label="Waybill number"),
                    # Clients are left out: their sheet repeats names, which isn't this case.
                    "Client_Name": {"kind": "text", "label": "Client"},
                    "Corridor_Name": link("Corridors", "Each waybill runs on one corridor")
                    | {"label": "Corridor"},
                    "Service_Description": {"kind": "text"},
                    "Volume_Discount_Pct": {"kind": "decimal"},
                    "Gross_Profit_NGN": {
                        "label": "Gross profit",
                        "worked_out": "=[Net freight revenue]-[Direct trip cogs]",
                    },
                    "Balance_Due_NGN": {
                        "label": "Balance due",
                        "worked_out": "=[Net freight revenue]-[Amount paid]",
                    },
                    "Waybill_Status": {
                        "kind": "enum",
                        "role": "status",
                        "options": ["Delivered & POD Signed", "In Transit", "Completed"],
                    },
                },
                icon="truck",
            ),
            t(
                "Clients",
                "Clients",
                {
                    # Not unique: a company's branches repeat its name.
                    "Client_Name": title(label="Client name"),
                    "Referred_By_Broker": {"kind": "text"},
                    "Primary_Cargo_Type": {"kind": "text"},
                },
                icon="users",
            ),
            t(
                "Credit sales",
                "Credit_Sales",
                {
                    "Credit_Ref": key(label="Credit ref"),
                    "Waybill_Number": {"kind": "text", "label": "Waybill number"},
                    "Client_Name": {"kind": "text", "label": "Client name"},
                },
                icon="credit-card",
            ),
        ],
    )


def checks(src: Path) -> dict:
    waybills = sheet_rows(src, "Freight_Waybills")
    clients = sheet_rows(src, "Clients")
    credit = sheet_rows(src, "Credit_Sales")
    used = {_name(c["Client_Name"]) for c in credit}
    names = {_name(c["Client_Name"]) for c in clients}
    never = names - used
    credit_count = {n: sum(1 for c in credit if _name(c["Client_Name"]) == n) for n in names}
    busy = {n for n, k in credit_count.items() if k > 1}
    owing = {
        n
        for n in names
        if sum(
            Decimal(str(c["Outstanding_Balance_NGN"] or 0))
            for c in credit
            if _name(c["Client_Name"]) == n
        )
        > 0
    }
    if len(names) == len(clients) or not never or not busy or not owing:
        raise SystemExit("ApexHaul: expected repeated client names and clients without credit")
    by_name = {"table": "Credit sales", "on": "Client name"}
    cancelled = [w for w in waybills if w["Waybill_Status"] == "Cancelled"]
    if len(cancelled) < 2:  # the case is about rows the rule misses, all cancelled
        raise SystemExit("ApexHaul: expected the file's cancelled waybills")
    open_one = next(w for w in waybills if w["Balance_Due_NGN"])
    return {
        "review": {
            "must": [
                {
                    "kind": "orphan_link",
                    "optional": True,
                    "message": "'AH-DOC-01'",
                    "choice": "empty",
                    "why": "Only a design that links drivers to fleet vehicles asks this. "
                    "AH-DOC-01 is the one assigned truck tag with no vehicle in Fleet_Vehicles, "
                    "so the question is correct (Sola, 10 Dec 2026); the driver keeps no truck.",
                }
            ]
        },
        "totals": [
            {
                "table": "Waybills",
                "field": "Balance due",
                "value": total(waybills, "Balance_Due_NGN"),
            },
            {
                "table": "Waybills",
                "field": "Gross profit",
                "value": total(waybills, "Gross_Profit_NGN"),
            },
        ],
        "ask": [
            {
                "q": "How much do clients still owe?",
                "query": {
                    "table": "Waybills",
                    "measures": [{"agg": "sum", "field": "Balance due"}],
                },
                "answer": [[total(waybills, "Balance_Due_NGN")]],
            },
            {
                "q": "How much freight revenue did we lose to cancelled waybills?",
                "query": {
                    "table": "Waybills",
                    "where": {
                        "all": [{"field": "Waybill status", "op": "eq", "value": "Cancelled"}]
                    },
                    "measures": [{"agg": "sum", "field": "Net freight revenue"}, {"agg": "count"}],
                },
                "answer": [[total(cancelled, "Net_Freight_Revenue_NGN"), len(cancelled)]],
            },
            # Questions across tables (ADR-33), matched by name.
            {
                "q": "Which of my clients has never used credit?",
                "query": {
                    "table": "Clients",
                    "where": {"all": [{"related": by_name, "has": "none"}]},
                    "measures": [{"agg": "count_distinct", "field": "Client name"}],
                },
                "answer": [[len(never)]],
            },
            {
                "q": "Which clients have used credit more than once?",
                "query": {
                    "table": "Clients",
                    "where": {"all": [{"related": by_name, "has": "gt", "value": 1}]},
                    "group_by": [{"field": "Client name"}],
                    # One per client, however many rows of the Clients sheet name it.
                    "measures": [{"agg": "count_distinct", "field": "Client name"}],
                },
                "answer": [[_title_of(clients, n), 1] for n in sorted(busy)],
            },
            {
                "q": "How many clients still owe on a credit sale?",
                "query": {
                    "table": "Clients",
                    "where": {
                        "all": [
                            {
                                "related": by_name
                                | {
                                    "where": {
                                        "all": [
                                            {
                                                "field": "Outstanding balance",
                                                "op": "gt",
                                                "value": 0,
                                            }
                                        ]
                                    }
                                },
                                "has": "any",
                            }
                        ]
                    },
                    "measures": [{"agg": "count_distinct", "field": "Client name"}],
                },
                "answer": [[len(owing)]],
            },
        ],
        "new_records": [
            {
                # A new waybill on credit: owes what it's worth less what was paid.
                "table": "Waybills",
                "values": {
                    "Waybill number": "WBL-99001",
                    "Client": open_one["Client_Name"],
                    "Dispatch date": TODAY,
                    "Loads count": 2,
                    "Rate per load": "500000",
                    "Volume discount pct": "0",
                    "Net freight revenue": "1000000",
                    "Direct trip cogs": "600000",
                    "Amount paid": "250000",
                    "Waybill status": "In Transit",
                },
                "expect": {"Balance due": "750000.00", "Gross profit": "400000.00"},
            },
            {
                # A cancelled one owes nothing, whatever it was worth.
                "table": "Waybills",
                "values": {
                    "Waybill number": "WBL-99002",
                    "Client": open_one["Client_Name"],
                    "Dispatch date": TODAY,
                    "Loads count": 1,
                    "Rate per load": "400000",
                    "Volume discount pct": "0",
                    "Net freight revenue": "400000",
                    "Direct trip cogs": "200000",
                    "Amount paid": "0",
                    "Waybill status": "Cancelled",
                },
                "expect": {"Balance due": money(Decimal(0))},
            },
        ],
    }


def _name(value) -> str:
    """A client's name as Syntropy matches it: no case, single spaces."""
    return " ".join(str(value or "").split()).lower()


def _title_of(rows, name: str) -> str:
    return next(r["Client_Name"] for r in rows if _name(r["Client_Name"]) == name)


def main() -> None:
    case_dir = CASES / SLUG
    src = case_dir / "files" / FILE
    write_case(
        case_dir,
        title="ApexHaul haulage (Sola's workbook: values only, cancelled waybills owe nothing)",
        business={
            "name": "ApexHaul Logistics & Freight",
            "business_type": "other",
            "description": "A haulage company in Lagos moving containers and bulk cargo along "
            "road corridors for corporate clients. We bill per load on waybills; clients pay "
            "upfront or on credit terms.",
            "quick_facts": ["I sell on credit"],
            "currency": "NGN",
        },
        files=[FILE],
        today=TODAY,
        design=design(src),
        values_file=src,
        # Client names repeat, so clients are found by the file row they came from.
        rows={"Clients": [r | {"#row": i} for i, r in enumerate(sheet_rows(src, "Clients"), 2)]},
        checks=checks(src),
    )


if __name__ == "__main__":
    main()
