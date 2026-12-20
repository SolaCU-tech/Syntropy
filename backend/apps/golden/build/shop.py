"""Mama Nkechi Provisions: a shop's sales log, kept as one CSV file.

One row per item sold, with the receipt number repeated on every item of the same receipt
(ADR-31: receipts and their items), so four tables come out of one file: customers,
products, receipts and sale items. Receipt numbers are plain numbers (they must stay text),
walk-in sales leave the customer blank, amounts are typed with commas, and the receipt total
is worked out by the AI from the items (ADR-32), with no formula to copy.

python -m apps.golden.build.shop
"""

import csv
import io
import random
from datetime import date, timedelta

from .expect import write_case
from .kit import CASES, grouped, link, money, proposal, title, total

SLUG = "shop"
TODAY = date(2026, 12, 10)

PRODUCTS = [
    ("Peak Milk 400g", 2800),
    ("Golden Penny Semovita 1kg", 1900),
    ("Indomie Chicken (carton)", 9500),
    ("Kings Oil 1L", 3400),
    ("Dangote Sugar 500g", 1200),
    ("Milo 500g", 4200),
    ("Mama Gold Rice 5kg", 11500),
    ("Titus Sardine", 1100),
    ("Bournvita 500g", 3900),
]
CUSTOMERS = ["Mrs Okafor", "Uche Stores", "Mr Adeyemi", "Aunty Bose", "Iya Basira"]
PAYMENTS = ["Cash", "Transfer", "POS"]


def data() -> list[dict]:
    """Receipts 3001.. with one to four items each; about a third are walk-in sales."""
    rng = random.Random(2410)
    lines = []
    day = date(2026, 10, 1)
    for n in range(40):
        receipt = 3001 + n
        day += timedelta(days=rng.choice([0, 1, 1, 2, 3]))
        customer = "" if rng.random() < 0.3 else rng.choice(CUSTOMERS)
        payment = rng.choice(PAYMENTS)
        for name, price in rng.sample(PRODUCTS, rng.randint(1, 4)):
            qty = rng.randint(1, 6)
            lines.append(
                {
                    "Receipt No": receipt,
                    "Date": day,
                    "Customer": customer,
                    "Item": name,
                    "Qty": qty,
                    "Unit Price": price,
                    "Amount": qty * price,
                    "Payment": payment,
                }
            )
    return lines


HEADERS = ["Receipt No", "Date", "Customer", "Item", "Qty", "Unit Price", "Amount", "Payment"]


def csv_text(lines: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADERS)
    for a in lines:
        writer.writerow(
            [
                a["Receipt No"],
                a["Date"].strftime("%d/%m/%Y"),
                a["Customer"],
                a["Item"],
                a["Qty"],
                f"{a['Unit Price']:,}",
                f"{a['Amount']:,}",
                a["Payment"],
            ]
        )
    return out.getvalue()


def receipts_of(lines: list[dict]) -> list[dict]:
    out: dict[int, dict] = {}
    for a in lines:
        r = out.setdefault(
            a["Receipt No"],
            {
                "Receipt No": a["Receipt No"],
                "Date": a["Date"],
                "Customer": a["Customer"] or None,
                "Payment": a["Payment"],
                "Total": 0,
            },
        )
        r["Total"] += a["Amount"]
    return list(out.values())


def first_seen(lines: list[dict], column: str) -> list[str]:
    seen: list[str] = []
    for a in lines:
        if a[column] and a[column] not in seen:
            seen.append(a[column])
    return seen


def rows_for_expected(lines: list[dict]) -> dict[str, list[dict]]:
    return {
        "Customers": [{"Customer": c} for c in first_seen(lines, "Customer")],
        "Products": [{"Item": p} for p in first_seen(lines, "Item")],
        "Receipts": receipts_of(lines),
        "Sale items": [
            {
                "#row": n + 2,
                "Receipt No": a["Receipt No"],
                "Item": a["Item"],
                "Qty": a["Qty"],
                "Unit Price": a["Unit Price"],
                "Amount": a["Amount"],
            }
            for n, a in enumerate(lines)
        ],
    }


def _field(label: str, kind: str, column: str | None, **extra) -> dict:
    return {
        "label": label,
        "kind": kind,
        "source_column": column,
        "required": False,
        "unique": False,
        "role": None,
        **extra,
    }


def design() -> dict:
    sheet = {"source_file": "sales_log.csv", "source_sheet": "sales_log"}
    return proposal(
        "A provisions shop that writes every item it sells on a sales log, with the receipt "
        "number on each item, the customer when it isn't a walk-in sale, and how it was paid.",
        [
            {
                "label": "Customers",
                **sheet,
                "one_record_per": "distinct_title",
                "icon": "users",
                "fields": [_field("Customer", "text", "Customer") | title()],
            },
            {
                "label": "Products",
                **sheet,
                "one_record_per": "distinct_title",
                "icon": "package",
                "fields": [_field("Product", "text", "Item") | title()],
            },
            {
                "label": "Receipts",
                **sheet,
                "one_record_per": "distinct_title",
                "icon": "receipt",
                "fields": [
                    _field("Receipt No", "text", "Receipt No") | title(),
                    _field("Date", "date", "Date", required=True, role="date"),
                    _field("Customer", "link", "Customer")
                    | link("Customers", "Each receipt is for one customer, or a walk-in sale"),
                    _field("Payment", "enum", "Payment", options=PAYMENTS),
                    _field(
                        "Total",
                        "money",
                        None,
                        role="money",
                        worked_out="=SUMIFS(Sale items![Amount], Sale items![Receipt], [Receipt No])",
                    ),
                ],
            },
            {
                "label": "Sale items",
                **sheet,
                "one_record_per": "row",
                "icon": "list",
                "fields": [
                    _field("Receipt", "link", "Receipt No", required=True)
                    | link("Receipts", "Each item is on one receipt"),
                    _field("Product", "link", "Item", required=True)
                    | link("Products", "Each item is one product"),
                    _field("Qty", "integer", "Qty", required=True, role="quantity"),
                    _field("Unit price", "money", "Unit Price", role="money"),
                    _field("Amount", "money", "Amount", role="money"),
                ],
            },
        ],
    )


def checks(lines: list[dict], rows: dict[str, list[dict]]) -> dict:
    receipts = rows["Receipts"]
    november = lambda r: r["Date"].month == 11  # noqa: E731
    some = next(r for r in receipts if r["Customer"])
    return {
        "review": {"must": []},
        "totals": [
            {"table": "Sale items", "field": "Amount", "value": total(lines, "Amount")},
            {"table": "Receipts", "field": "Total", "value": total(receipts, "Total")},
        ],
        "ask": [
            {
                "q": "How much came in by each payment method?",
                "query": {
                    "table": "Receipts",
                    "group_by": [{"field": "Payment"}],
                    "measures": [{"agg": "sum", "field": "Total"}, {"agg": "count"}],
                },
                "answer": [
                    [
                        p,
                        total(receipts, "Total", lambda r, p=p: r["Payment"] == p),
                        sum(1 for r in receipts if r["Payment"] == p),
                    ]
                    for p in PAYMENTS
                    if any(r["Payment"] == p for r in receipts)
                ],
            },
            {
                "q": "Which 3 products sold the most units?",
                "query": {
                    "table": "Sale items",
                    "group_by": [{"field": "Product"}],
                    "measures": [{"agg": "sum", "field": "Qty"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 3,
                },
                "answer": [
                    [k, int(float(v))] for k, v in grouped(lines, lambda a: a["Item"], "Qty", top=3)
                ],
                "ordered": True,
            },
            {
                "q": "What were sales in November?",
                "query": {
                    "table": "Receipts",
                    "where": {"all": [{"field": "Date", "op": "in_period", "value": "last_month"}]},
                    "measures": [{"agg": "sum", "field": "Total"}],
                },
                "answer": [[total(receipts, "Total", november)]],
            },
            {
                "q": f"How much has {some['Customer']} spent?",
                "query": {
                    "table": "Receipts",
                    "where": {
                        "all": [
                            {
                                "field": "Customer",
                                "via": ["Customer"],
                                "op": "eq",
                                "value": some["Customer"],
                            }
                        ]
                    },
                    "measures": [{"agg": "sum", "field": "Total"}],
                },
                "answer": [[total(receipts, "Total", lambda r: r["Customer"] == some["Customer"])]],
            },
        ],
        "new_records": [
            {
                "table": "Sale items",
                "values": {
                    "Receipt": str(some["Receipt No"]),
                    "Product": "Milo 500g",
                    "Qty": 2,
                    "Unit price": "4200",
                    "Amount": "8400",
                },
                "expect": {"Amount": "8400.00"},
                "effects": [
                    {
                        "table": "Receipts",
                        "key": "Receipt No",
                        "record": str(some["Receipt No"]),
                        "field": "Total",
                        "value": money(some["Total"] + 8400),
                    }
                ],
            }
        ],
    }


def main() -> None:
    case_dir = CASES / SLUG
    lines = data()
    (case_dir / "files").mkdir(parents=True, exist_ok=True)
    (case_dir / "files" / "sales_log.csv").write_text(csv_text(lines), encoding="utf-8")
    rows = rows_for_expected(lines)
    write_case(
        case_dir,
        title="Mama Nkechi Provisions (one CSV sales log, receipts with many items)",
        business={
            "name": "Mama Nkechi Provisions",
            "business_type": "retail_shop",
            "description": "A provisions shop in Surulere. I write every item I sell on my "
            "sales log with the receipt number; regular customers by name, walk-ins blank.",
            "quick_facts": [],
            "currency": "NGN",
        },
        files=["sales_log.csv"],
        today=TODAY.isoformat(),
        design=design(),
        rows=rows,
        checks=checks(lines, rows),
    )


if __name__ == "__main__":
    main()
