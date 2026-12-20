"""Glow Studio: a hair and beauty salon's appointment book, kept as three CSV files.

No formulas anywhere, so every worked-out value comes from the AI's reasoning (ADR-32) and
is checked against the rows. Money typed with ₦ and commas, a discount typed as "1k", day-
first dates, client names typed with different capitals and stray spaces (one client),
percent commissions written "10%", and a clients table split out of the appointments.

python -m apps.golden.build.salon
"""

import csv
import io
import random
from datetime import date, timedelta
from decimal import Decimal

from .expect import write_case
from .kit import CASES, draft_table, grouped, link, money, proposal, title, total

SLUG = "salon"
TODAY = date(2026, 12, 10)

SERVICES = [
    ("Wash & set", "Hair", 6500, 60),
    ("Knotless braids (medium)", "Hair", 25000, 300),
    ("Silk press", "Hair", 15000, 120),
    ("Barbing & lining", "Barbing", 4000, 30),
    ("Gel manicure", "Nails", 8000, 45),
    ("Acrylic full set", "Nails", 15000, 90),
    ("Pedicure", "Nails", 7000, 50),
    ("Full face makeup", "Makeup", 20000, 75),
]
STYLISTS = [
    ("Tolu", "08099887766", "10%"),
    ("Blessing", "08122334455", "12%"),
    ("Ahmed", "07033445566", "8%"),
    ("Kiki", "09055667788", "15%"),
]
CLIENTS = [
    "Ada Lawal",
    "Bisi Ogun",
    "Chioma Eze",
    "Dami Bello",
    "Ejiro Okoro",
    "Funke Ade",
    "Hadiza Musa",
    "Ivie Osa",
    "Jadesola King",
    "Kemi Bankole",
]


def naira(n: int) -> str:
    return f"₦{n:,}"


def data():
    rng = random.Random(1210)
    appts = []
    for _ in range(80):
        svc = rng.choice(SERVICES)
        stylist = rng.choice(STYLISTS)[0]
        if svc[1] == "Barbing":
            stylist = "Ahmed"
        client = rng.choice(CLIENTS)
        typed = client
        when = date(2026, 9, 1) + timedelta(days=rng.randint(0, 99))
        discount = rng.choices([0, 500, 1000, 2000], [70, 10, 15, 5])[0]
        status = rng.choices(["Done", "Cancelled", "No show"], [88, 7, 5])[0]
        appts.append(
            {
                "Date": when,
                "Client": client,
                "typed_client": typed,
                "Service": svc[0],
                "Stylist": stylist,
                "Price": svc[2],
                "Discount": discount,
                "Total": svc[2] - discount,
                "Paid By": rng.choice(["Transfer", "POS", "Cash"]),
                "Status": status,
            }
        )
    appts.sort(key=lambda a: a["Date"])
    adas = [a for a in appts if a["Client"] == "Ada Lawal"]
    for a in adas[1::2]:
        a["typed_client"] = "ada lawal "  # the same client, typed in a hurry
    return appts


def csv_text(headers: list[str], rows: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return out.getvalue()


APPT_HEADERS = [
    "Date",
    "Client",
    "Service",
    "Stylist",
    "Price",
    "Discount",
    "Total",
    "Paid By",
    "Status",
]


def files(appts) -> dict[str, str]:
    rows = []
    for a in appts:
        discount = "" if not a["Discount"] else naira(a["Discount"])
        rows.append(
            [
                a["Date"].strftime("%d/%m/%Y"),
                a["typed_client"],
                a["Service"],
                a["Stylist"],
                naira(a["Price"]),
                discount,
                f"{a['Total']:,}",
                a["Paid By"],
                a["Status"],
            ]
        )
    # One discount typed the short way.
    k = next(i for i, a in enumerate(appts) if a["Discount"] == 1000)
    rows[k][5] = "1k"
    return {
        "services.csv": csv_text(
            ["Service", "Category", "Price", "Duration (mins)"],
            [[s, c, naira(p), str(m)] for s, c, p, m in SERVICES],
        ),
        "stylists.csv": csv_text(["Stylist", "Phone", "Commission"], [list(s) for s in STYLISTS]),
        "appointments.csv": csv_text(APPT_HEADERS, rows),
    }


def rows_for_expected(appts):
    by_client: dict[str, dict] = {}
    for a in appts:
        c = by_client.setdefault(a["Client"], {"Client": a["Client"]})
        c.setdefault("_first", a)
    clients = []
    for name in sorted(
        by_client, key=lambda n: next(i for i, a in enumerate(appts) if a["Client"] == n)
    ):
        mine = [a for a in appts if a["Client"] == name]
        done = [a for a in mine if a["Status"] == "Done"]
        clients.append(
            {"Client": name, "Visits": len(mine), "Total spent": sum(a["Total"] for a in done)}
        )
    return {
        "Appointments": [
            # File row numbers name the records: nothing else on an appointment is unique.
            {"#row": n + 2, **{h: a[h] for h in APPT_HEADERS}, "Discount": a["Discount"] or None}
            for n, a in enumerate(appts)
        ],
        "Clients": clients,
        "services": [
            {"Service": s, "Category": c, "Price": p, "Duration (mins)": m}
            for s, c, p, m in SERVICES
        ],
        "stylists": [
            {"Stylist": s, "Phone": ph, "Commission": Decimal(c.rstrip("%")) / 100}
            for s, ph, c in STYLISTS
        ],
    }


def design(rows) -> dict:
    appts = rows["Appointments"]
    return proposal(
        "A hair and beauty salon that books clients for services with its stylists and "
        "records what each appointment cost and how it was paid.",
        [
            draft_table(
                "Services",
                "services.csv",
                "services",
                rows["services"],
                {
                    "Service": title(label="Service", unique=True),
                    "Category": {"kind": "enum", "options": ["Hair", "Barbing", "Nails", "Makeup"]},
                    "Price": {"kind": "money", "role": "money"},
                    "Duration (mins)": {"label": "Duration (mins)", "kind": "integer"},
                },
                icon="scissors",
            ),
            draft_table(
                "Stylists",
                "stylists.csv",
                "stylists",
                rows["stylists"],
                {
                    "Stylist": title(label="Stylist", unique=True),
                    "Phone": {"kind": "text", "unique": True},
                    "Commission": {"kind": "decimal"},
                },
                icon="user-round",
            ),
            {
                "label": "Clients",
                "source_file": "appointments.csv",
                "source_sheet": "appointments",
                "one_record_per": "distinct_title",
                "icon": "user",
                "fields": [
                    {
                        "label": "Client",
                        "kind": "text",
                        "source_column": "Client",
                        "required": True,
                        "unique": False,
                        "role": "title",
                    },
                    {
                        "label": "Visits",
                        "kind": "integer",
                        "source_column": None,
                        "required": False,
                        "unique": False,
                        "role": None,
                        "worked_out": "=COUNTIFS(Appointments![Client], [Client])",
                    },
                    {
                        "label": "Total spent",
                        "kind": "money",
                        "source_column": None,
                        "required": False,
                        "unique": False,
                        "role": "money",
                        "worked_out": '=SUMIFS(Appointments![Total], Appointments![Client], [Client], Appointments![Status], "Done")',
                    },
                ],
            },
            draft_table(
                "Appointments",
                "appointments.csv",
                "appointments",
                appts,
                {
                    "Date": {"kind": "date", "role": "date", "required": True},
                    "Client": link("Clients", "Each appointment is for one client")
                    | {"required": True},
                    "Service": link("Services", "Each appointment is for one service")
                    | {"required": True},
                    "Stylist": link("Stylists", "Each appointment is with one stylist"),
                    "Price": {
                        "kind": "money",
                        "role": "money",
                        "worked_out": "=XLOOKUP([Service], Services![Service], Services![Price])",
                    },
                    "Discount": {"kind": "money", "role": "money"},
                    "Total": {
                        "kind": "money",
                        "role": "money",
                        "worked_out": "=[Price]-[Discount]",
                    },
                    "Paid By": {"label": "Paid by"},
                    "Status": {"role": "status"},
                },
                icon="calendar",
            ),
        ],
    )


def checks(rows) -> dict:
    appts = rows["Appointments"]
    cats = {s[0]: s[1] for s in SERVICES}
    done = lambda a: a["Status"] == "Done"  # noqa: E731
    ada = next(c for c in rows["Clients"] if c["Client"] == "Ada Lawal")
    return {
        "review": {
            "must": [
                {
                    "kind": "unreadable_value",
                    "table": "Appointments",
                    "field": "Discount",
                    "message": "'1k'",
                    "choice": "use_suggestion",
                },
                {
                    # The same cell again, as a total: by design (eval case 03), it goes
                    # away once the '1k' question is answered.
                    "kind": "reconciliation_mismatch",
                    "table": "Appointments",
                    "field": "Discount",
                    "message": "adds up",
                    "optional": True,
                },
            ]
        },
        "totals": [
            {"table": "Appointments", "field": "Total", "value": total(appts, "Total")},
            {"table": "Appointments", "field": "Discount", "value": total(appts, "Discount")},
        ],
        "ask": [
            {
                "q": "How much did each stylist bring in?",
                "query": {
                    "table": "Appointments",
                    "where": {"all": [{"field": "Status", "op": "eq", "value": "Done"}]},
                    "group_by": [{"field": "Stylist"}],
                    "measures": [{"agg": "sum", "field": "Total"}, {"agg": "count"}],
                },
                "answer": [
                    [
                        s,
                        money(sum(a["Total"] for a in appts if done(a) and a["Stylist"] == s)),
                        sum(1 for a in appts if done(a) and a["Stylist"] == s),
                    ]
                    for s in sorted({a["Stylist"] for a in appts if done(a)})
                ],
            },
            {
                "q": "Which service category makes the most?",
                "query": {
                    "table": "Appointments",
                    "where": {"all": [{"field": "Status", "op": "eq", "value": "Done"}]},
                    "group_by": [{"field": "Category", "via": ["Service"]}],
                    "measures": [{"agg": "sum", "field": "Total"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                },
                "answer": grouped(appts, lambda a: cats[a["Service"]], "Total", done, top=4),
                "ordered": True,
            },
            {
                "q": "How many times has Ada Lawal visited?",
                "query": {
                    "table": "Appointments",
                    "where": {
                        "all": [
                            {
                                "field": "Client",
                                "via": ["Client"],
                                "op": "contains",
                                "value": "Ada Lawal",
                            }
                        ]
                    },
                    "measures": [{"agg": "count"}],
                },
                "answer": [[ada["Visits"]]],
            },
        ],
        "new_records": [
            {
                "table": "Appointments",
                "values": {
                    "Date": TODAY.isoformat(),
                    "Client": "Ada Lawal",
                    "Service": "Silk press",
                    "Stylist": "Tolu",
                    "Discount": "1000",
                    "Paid by": "Transfer",
                    "Status": "Done",
                },
                "expect": {"Price": "15000.00", "Total": "14000.00"},
                "effects": [
                    {
                        "table": "Clients",
                        "key": "Client",
                        "record": "Ada Lawal",
                        "field": "Visits",
                        "value": ada["Visits"] + 1,
                    },
                    {
                        "table": "Clients",
                        "key": "Client",
                        "record": "Ada Lawal",
                        "field": "Total spent",
                        "value": money(ada["Total spent"] + 14000),
                    },
                ],
            }
        ],
    }


def main() -> None:
    case_dir = CASES / SLUG
    appts = data()
    texts = files(appts)
    (case_dir / "files").mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (case_dir / "files" / name).write_text(text, encoding="utf-8")
    rows = rows_for_expected(appts)
    write_case(
        case_dir,
        title="Glow Studio salon (CSV only, AI-reasoned rules, '1k', ₦ amounts)",
        business={
            "name": "Glow Studio",
            "business_type": "services",
            "description": "A hair, nails and makeup salon in Yaba with four stylists. Clients "
            "book a service, sometimes get a small discount, and pay by transfer, POS or cash.",
            "quick_facts": [],
            "currency": "NGN",
        },
        files=list(texts),
        today=TODAY.isoformat(),
        design=design(rows),
        rows=rows,
        checks=checks(rows),
    )


if __name__ == "__main__":
    main()
