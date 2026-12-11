"""Held-out case: a community pharmacy's stock and sales workbook (formulas with results).

A held-out case is never used to tune prompts or code (ADR-34): it is scored at the end of
each phase to show whether a change helps on a file nobody prepared for. It is not run in
CI; run it with ``python manage.py run_golden --holdout``.

Products work out units sold (SUMIFS over sales that weren't returned) and stock on hand
(opening stock + deliveries - units sold). Sales look up the product's name and price and
work out a line total with a discount. HMO sales are paid by the patient's insurer.

python -m apps.golden.build.pharmacy
"""

import datetime as dt
import random
import shutil
from decimal import ROUND_HALF_UP, Decimal

from .expect import write_case
from .kit import (
    HOLDOUT,
    draft_table,
    key,
    link,
    money,
    proposal,
    recalculate,
    same_as_spreadsheet,
    sheet_rows,
    title,
    total,
    write_workbook,
)

SLUG = "pharmacy"
FILE = "Kemi_Care_Pharmacy_Stock_and_Sales.xlsx"
TODAY = "2026-12-10"

PRODUCTS = [
    ("Paracetamol 500mg (x10)", "Analgesic", 350, 220),
    ("Ibuprofen 400mg (x10)", "Analgesic", 600, 390),
    ("Amoxicillin 500mg (x21)", "Antibiotic", 1800, 1250),
    ("Ciprofloxacin 500mg (x10)", "Antibiotic", 2200, 1500),
    ("Artemether/Lumefantrine (x24)", "Antimalarial", 2500, 1700),
    ("Vitamin C 1000mg (x30)", "Vitamins", 1500, 900),
    ("Multivitamin syrup 200ml", "Vitamins", 2100, 1400),
    ("Cough syrup 100ml", "Cough & Cold", 1200, 760),
    ("Loratadine 10mg (x10)", "Cough & Cold", 800, 500),
    ("ORS sachets (x5)", "Rehydration", 500, 300),
    ("Hand sanitizer 250ml", "Hygiene", 1100, 650),
    ("Metformin 500mg (x30)", "Diabetes", 1600, 1050),
]
SUPPLIERS = ["Emzor Depot Ikeja", "Fidson Distributor", "May & Baker Agent"]
PAYMENTS = ["Cash", "POS", "Transfer", "HMO"]


def build_rows():
    rng = random.Random(4417)
    products = []
    for i, (name, cat, price, cost) in enumerate(PRODUCTS, 1):
        products.append(
            {
                "Product_Code": f"KCP-{i:03d}",
                "Product_Name": name,
                "Category": cat,
                "Unit_Price_NGN": price,
                "Cost_Price_NGN": cost,
                "Reorder_Level": rng.choice([10, 15, 20]),
                "Opening_Stock": rng.randint(40, 90),
            }
        )
    deliveries = []
    start = dt.date(2026, 11, 1)
    for i in range(1, 15):
        p = rng.choice(products)
        deliveries.append(
            {
                "Delivery_Ref": f"DLV-{2600 + i}",
                "Delivery_Date": start + dt.timedelta(days=2 * i),
                "Supplier": rng.choice(SUPPLIERS),
                "Product_Code": p["Product_Code"],
                "Qty_Received": rng.choice([12, 20, 24, 30]),
            }
        )
    sales = []
    for i in range(1, 91):
        p = rng.choice(products)
        qty = rng.choice([1, 1, 1, 2, 2, 3])
        disc = rng.choice([0, 0, 0, 0, 0.05, 0.1])
        status = "Returned" if i % 17 == 0 else "Completed"
        price = p["Unit_Price_NGN"]
        line = (Decimal(qty) * Decimal(price) * (1 - Decimal(str(disc)))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        sales.append(
            {
                "Sale_ID": f"S-{i:04d}",
                "Sale_Date": start + dt.timedelta(days=(i * 37) % 39),
                "Product_Code": p["Product_Code"],
                "Product_Name": p["Product_Name"],
                "Qty": qty,
                "Unit_Price_NGN": price,
                "Discount_Pct": disc,
                "Line_Total_NGN": float(line),
                "Payment_Method": rng.choice(PAYMENTS),
                "Sale_Status": status,
            }
        )
    for p in products:
        code = p["Product_Code"]
        sold = sum(
            s["Qty"] for s in sales if s["Product_Code"] == code and s["Sale_Status"] != "Returned"
        )
        received = sum(d["Qty_Received"] for d in deliveries if d["Product_Code"] == code)
        p["Units_Sold"] = sold
        p["Qty_Received"] = received
        p["Stock_On_Hand"] = p["Opening_Stock"] + received - sold
    return products, sales, deliveries


def write_file(path, products, sales, deliveries):
    p_head = [
        "Product_Code",
        "Product_Name",
        "Category",
        "Unit_Price_NGN",
        "Cost_Price_NGN",
        "Reorder_Level",
        "Opening_Stock",
        "Qty_Received",
        "Units_Sold",
        "Stock_On_Hand",
    ]
    p_rows = []
    for n, p in enumerate(products, 2):
        p_rows.append(
            [
                p["Product_Code"],
                p["Product_Name"],
                p["Category"],
                p["Unit_Price_NGN"],
                p["Cost_Price_NGN"],
                p["Reorder_Level"],
                p["Opening_Stock"],
                f"=SUMIF(Deliveries!D:D,A{n},Deliveries!E:E)",
                f'=SUMIFS(Sales!E:E,Sales!C:C,A{n},Sales!J:J,"<>Returned")',
                f"=G{n}+H{n}-I{n}",
            ]
        )
    s_head = [
        "Sale_ID",
        "Sale_Date",
        "Product_Code",
        "Product_Name",
        "Qty",
        "Unit_Price_NGN",
        "Discount_Pct",
        "Line_Total_NGN",
        "Payment_Method",
        "Sale_Status",
    ]
    s_rows = []
    for n, s in enumerate(sales, 2):
        s_rows.append(
            [
                s["Sale_ID"],
                s["Sale_Date"],
                s["Product_Code"],
                f"=VLOOKUP(C{n},Products!A:B,2,FALSE)",
                s["Qty"],
                f"=VLOOKUP(C{n},Products!A:D,4,FALSE)",
                s["Discount_Pct"],
                f"=ROUND(E{n}*F{n}*(1-G{n}),2)",
                s["Payment_Method"],
                s["Sale_Status"],
            ]
        )
    d_head = ["Delivery_Ref", "Delivery_Date", "Supplier", "Product_Code", "Qty_Received"]
    d_rows = [[d[h] for h in d_head] for d in deliveries]
    write_workbook(
        path,
        {
            "Products": {"headers": p_head, "rows": p_rows},
            "Sales": {"headers": s_head, "rows": s_rows},
            "Deliveries": {"headers": d_head, "rows": d_rows},
        },
    )


def design(src) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, sheet_rows(src, sheet), overrides, **kw)

    return proposal(
        "A community pharmacy selling medicines and health products over the counter, "
        "restocked by distributor deliveries.",
        [
            t(
                "Products",
                "Products",
                {
                    "Product_Code": key(label="Product code"),
                    "Product_Name": title(label="Product name", unique=True),
                    "Category": {"kind": "text"},
                    "Opening_Stock": {"kind": "integer", "role": "quantity"},
                },
                icon="pill",
            ),
            t(
                "Sales",
                "Sales",
                {
                    "Sale_ID": key(label="Sale ID"),
                    "Product_Code": link("Products", "Each sale is of one product")
                    | {"label": "Product"},
                    "Product_Name": None,
                    "Discount_Pct": {"kind": "decimal"},
                    "Sale_Status": {
                        "kind": "enum",
                        "role": "status",
                        "options": ["Completed", "Returned"],
                    },
                },
                icon="receipt",
            ),
            t(
                "Deliveries",
                "Deliveries",
                {
                    "Delivery_Ref": key(label="Delivery ref"),
                    "Product_Code": link("Products", "Each delivery brings one product")
                    | {"label": "Product"},
                },
                icon="truck",
            ),
        ],
    )


def main() -> None:
    case_dir = HOLDOUT / SLUG
    src = case_dir / "files" / FILE
    products, sales, deliveries = build_rows()
    write_file(src, products, sales, deliveries)
    calc = recalculate(src)
    # Upload the file as a spreadsheet program saves it: formulas with their results.
    shutil.copy(calc, src)
    same_as_spreadsheet(products, sheet_rows(calc, "Products"), "Products")
    same_as_spreadsheet(sales, sheet_rows(calc, "Sales"), "Sales")
    completed = [s for s in sales if s["Sale_Status"] == "Completed"]
    write_case(
        case_dir,
        title="Held out: Kemi Care pharmacy (formulas, stock, returned sales)",
        notes="Held out (ADR-34): never tune prompts or code on this case.",
        business={
            "name": "Kemi Care Pharmacy",
            "business_type": "retail_shop",
            "description": "A community pharmacy in Surulere. We sell medicines and health "
            "products over the counter, some paid by patients' HMOs, and restock from "
            "distributors every few days. Customers sometimes return items.",
            "quick_facts": ["I keep stock"],
            "currency": "NGN",
        },
        files=[FILE],
        today=TODAY,
        design=design(calc),
        values_file=calc,
        checks={
            "review": {"must": []},
            # Syntropy shows the starting stock as "Stock count" (ADR-29).
            "renamed": {"Products": {"Opening stock": "Stock count"}},
            "totals": [
                {"table": "Sales", "field": "Line total", "value": total(sales, "Line_Total_NGN")},
                {
                    "table": "Sales",
                    "field": "Line total",
                    "where": {"all": [{"field": "Sale status", "op": "eq", "value": "Completed"}]},
                    "value": money(sum(Decimal(str(s["Line_Total_NGN"])) for s in completed)),
                },
            ],
            "stock": [
                {
                    "table": "Products",
                    "key": "Product code",
                    "values": {p["Product_Code"]: p["Stock_On_Hand"] for p in products},
                }
            ],
        },
    )


if __name__ == "__main__":
    main()
