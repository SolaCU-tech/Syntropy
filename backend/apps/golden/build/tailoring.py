"""Held-out case: a tailoring shop's orders and customers (CSV files, values only).

A held-out case is never used to tune prompts or code (ADR-34): it is scored at the end of
each phase. Run it with ``python manage.py run_golden --holdout``.

No formulas, so every worked-out column has to come from the AI's reasoning, checked on the
rows. An order's balance is price - deposit - paid later, except cancelled orders, which owe
nothing. Customers are found by phone number (two different customers share a name) and
carry an order count and a total spent over their orders that weren't cancelled.

python -m apps.golden.build.tailoring
"""

import csv
import datetime as dt
import random

from .expect import write_case
from .kit import HOLDOUT, draft_table, key, link, money, proposal, title, total

SLUG = "tailoring"
TODAY = "2026-12-10"
FIRST = ["Bisi", "Tunde", "Ngozi", "Emeka", "Halima", "Femi", "Chioma", "Yusuf", "Kemi", "Uche"]
LAST = ["Adeyemi", "Okafor", "Bello", "Eze", "Lawal", "Nwosu", "Ogunleye"]
GARMENTS = [
    ("Agbada", 45000),
    ("Kaftan", 18000),
    ("Ankara gown", 22000),
    ("Suit", 60000),
    ("Buba and sokoto", 25000),
    ("Iro and buba", 28000),
    ("Shirt", 9000),
]


def build_rows():
    rng = random.Random(9071)
    customers = []
    seen = set()
    while len(customers) < 24:
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if name in seen and len(customers) != 11:
            continue
        seen.add(name)
        phone = f"080{rng.randint(10000000, 99999999)}"
        customers.append(
            {
                "Customer_Name": name,
                "Phone": phone,
                "Area": rng.choice(["Ikeja", "Yaba", "Lekki", "Surulere", "Ikorodu"]),
            }
        )
    # Two different customers with the same name, told apart by phone.
    customers[11]["Customer_Name"] = customers[3]["Customer_Name"]
    orders = []
    start = dt.date(2026, 9, 1)
    for i in range(1, 71):
        c = rng.choice(customers)
        garment, base = rng.choice(GARMENTS)
        price = base + rng.choice([0, 0, 2000, 5000])
        deposit = rng.choice([price // 2, price // 2, price, 10000 if price > 10000 else price])
        status = rng.choice(["Delivered", "Delivered", "Delivered", "Ready", "In progress"])
        if i % 13 == 0:
            status = "Cancelled"
        later = 0
        if status == "Delivered":
            later = price - deposit
        elif status == "Ready" and rng.random() < 0.5:
            later = (price - deposit) // 2
        balance = 0 if status == "Cancelled" else price - deposit - later
        orders.append(
            {
                "Order_No": f"ORD-{500 + i}",
                "Order_Date": (start + dt.timedelta(days=i)).isoformat(),
                "Customer_Phone": c["Phone"],
                "Customer_Name": c["Customer_Name"],
                "Garment": garment,
                "Price": price,
                "Deposit": deposit,
                "Paid_Later": later,
                "Balance": balance,
                "Status": status,
            }
        )
    for c in customers:
        mine = [o for o in orders if o["Customer_Phone"] == c["Phone"]]
        c["Orders_Count"] = len(mine)
        c["Total_Spent"] = sum(o["Price"] for o in mine if o["Status"] != "Cancelled")
    return customers, orders


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def design(customers, orders) -> dict:
    return proposal(
        "A tailoring shop sewing garments to order; customers pay a deposit and the rest later.",
        [
            draft_table(
                "Customers",
                "customers.csv",
                "customers",
                customers,
                {
                    "Customer_Name": title(label="Customer name"),
                    "Phone": key(label="Phone"),
                    "Area": {"kind": "text"},
                    "Orders_Count": {
                        "label": "Orders count",
                        "kind": "integer",
                        "worked_out": "count of Orders for this customer",
                    },
                    "Total_Spent": {
                        "label": "Total spent",
                        "kind": "money",
                        "worked_out": "sum of Orders price for this customer",
                    },
                },
                icon="users",
            ),
            draft_table(
                "Orders",
                "orders.csv",
                "orders",
                orders,
                {
                    "Order_No": key(label="Order no"),
                    "Order_Date": {"kind": "date", "label": "Order date"},
                    "Customer_Phone": link("Customers", "Each order is for one customer")
                    | {"label": "Customer"},
                    "Customer_Name": None,
                    "Garment": {"kind": "text"},
                    "Price": {"kind": "money", "role": "money"},
                    "Deposit": {"kind": "money", "role": "money"},
                    "Paid_Later": {"kind": "money", "role": "money", "label": "Paid later"},
                    "Balance": {
                        "kind": "money",
                        "role": "money",
                        "worked_out": "=[Price]-[Deposit]-[Paid later]",
                    },
                    "Status": {
                        "kind": "enum",
                        "role": "status",
                        "options": ["Delivered", "Ready", "In progress", "Cancelled"],
                    },
                },
                icon="scissors",
            ),
        ],
    )


def main() -> None:
    case_dir = HOLDOUT / SLUG
    customers, orders = build_rows()
    write_csv(case_dir / "files" / "customers.csv", customers)
    write_csv(case_dir / "files" / "orders.csv", orders)
    write_case(
        case_dir,
        title="Held out: Ade Stitches tailoring (CSV, balances, customer totals by phone)",
        notes="Held out (ADR-34): never tune prompts or code on this case.",
        business={
            "name": "Ade Stitches",
            "business_type": "services",
            "description": "A tailoring shop in Ikeja. Customers order native and English "
            "wear; they pay a deposit when ordering and the rest on pickup. We keep each "
            "customer's phone number.",
            "quick_facts": ["I sell on credit"],
            "currency": "NGN",
        },
        files=["customers.csv", "orders.csv"],
        today=TODAY,
        design=design(customers, orders),
        rows={"Customers": customers, "Orders": orders},
        checks={
            "review": {"must": []},
            "totals": [
                {"table": "Orders", "field": "Balance", "value": total(orders, "Balance")},
                {"table": "Orders", "field": "Price", "value": total(orders, "Price")},
                {
                    "table": "Customers",
                    "field": "Total spent",
                    "value": money(sum(c["Total_Spent"] for c in customers)),
                },
            ],
        },
    )


if __name__ == "__main__":
    main()
