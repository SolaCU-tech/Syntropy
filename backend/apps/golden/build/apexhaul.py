"""ApexHaul: a haulage company's waybills (Sola's workbook, values only, no formulas).

No formula anywhere, so the worked-out columns come from the AI's reasoning, checked against
the rows. Balance due is Net freight revenue − Amount paid on every waybill except the three
cancelled ones, which hold 0: the review should take that as the rule's exception ("0 when
Waybill status is Cancelled") instead of asking about 3 rows that don't match.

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
        ],
    )


def checks(src: Path) -> dict:
    waybills = sheet_rows(src, "Freight_Waybills")
    cancelled = [w for w in waybills if w["Waybill_Status"] == "Cancelled"]
    if len(cancelled) < 2:  # the case is about rows the rule misses, all cancelled
        raise SystemExit("ApexHaul: expected the file's cancelled waybills")
    open_one = next(w for w in waybills if w["Balance_Due_NGN"])
    return {
        "review": {"must": []},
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
        checks=checks(src),
    )


if __name__ == "__main__":
    main()
