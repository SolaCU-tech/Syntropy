"""TimberCraft: a furniture workshop and showroom selling upfront and on credit (Sola's
workbook, formulas saved without results, cross-sheet text and date lookups).

python -m apps.golden.build.timbercraft
"""

from decimal import Decimal
from pathlib import Path

from .expect import write_case
from .kit import (
    CASES,
    draft_table,
    grouped,
    key,
    link,
    money,
    month,
    proposal,
    recalculate,
    sheet_rows,
    title,
    total,
)

SLUG = "timbercraft"
FILE = "TimberCraft_Operations.xlsx"
TODAY = "2026-12-10"


def design(src: Path) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, sheet_rows(src, sheet), overrides, **kw)

    collection = link("Collections", "Each record belongs to one collection")
    staff = lambda s, **kw: link("Staff", s) | kw  # noqa: E731
    return proposal(
        "A bespoke furniture workshop with a Lekki showroom that builds collections in "
        "production batches and sells to homeowners and trade clients, upfront or on credit.",
        [
            t(
                "Collections",
                "Design_Collections",
                {
                    "Collection_Code": key(label="Collection code"),
                    "Collection_Name": title(label="Collection name", unique=True),
                    "Year": {"kind": "integer"},
                    "Lead_Designer": staff(
                        "Each collection has one lead designer", label="Lead designer"
                    ),
                },
                icon="layers",
            ),
            t(
                "Products",
                "Furniture_Catalog",
                {
                    "SKU_Code": key(label="SKU code"),
                    "Collection_Name": {**collection, "label": "Collection"},
                    "Product_Name": title(label="Product name", unique=True),
                    "Primary_Material_Item": link(
                        "Materials",
                        "Each product is made mainly from one material",
                        label="Primary material",
                    ),
                    "Dimensions_Spec": {"kind": "text"},
                    "Lead_Artisan": staff(
                        "Each product has one lead artisan", label="Lead artisan"
                    ),
                    "Finish_Style": {"kind": "text"},
                    "Demand_Tier": {"kind": "enum", "options": ["A", "B"]},
                },
                icon="sofa",
            ),
            t(
                "Suppliers",
                "Timber_Suppliers",
                {
                    "Supplier_Name": title(label="Supplier name", unique=True),
                    "Contact_Email": {"label": "Contact email", "unique": True},
                    "Min_Order_NGN": {"label": "Minimum order"},
                },
                icon="truck",
            ),
            t(
                "Materials",
                "Material_Inventory",
                {
                    "Material_Code": key(label="Material code"),
                    "Supplier_Name": link("Suppliers", "Each material comes from one supplier")
                    | {"label": "Supplier"},
                    "Material_Name": title(label="Material name", unique=True),
                    "Unit_Of_Measure": {"kind": "text"},
                    "Warehouse_Bay": {"kind": "text"},
                    "Qty_On_Hand": {"label": "Qty on hand", "role": "quantity"},
                },
                icon="warehouse",
            ),
            t(
                "Staff",
                "Workshop_Staff",
                {
                    "Full_Name": title(label="Full name", unique=True),
                    "Role": {"kind": "text"},
                    "Assigned_Machine_Tag": link("Machines", "Each staff member runs one machine")
                    | {"label": "Assigned machine"},
                    "Hourly_Wage_NGN": {"label": "Hourly wage"},
                },
                icon="users",
            ),
            t(
                "Machines",
                "Workshop_Machinery",
                {
                    "Machine_Tag": key(label="Machine tag", role="title"),
                    "Assigned_Operator": staff(
                        "Each machine has one operator", label="Assigned operator"
                    ),
                    "Operating_Hours_Logged": {"label": "Operating hours logged"},
                },
                icon="wrench",
            ),
            t(
                "Production batches",
                "Production_Batches",
                {
                    "Batch_Ref": key(label="Batch ref", role="title"),
                    "Product_Name": link("Products", "Each batch builds one product")
                    | {"label": "Product", "required": True},
                    "Collection_Name": {**collection, "label": "Collection"},
                    "Lead_Artisan": staff("Each batch has one lead artisan", label="Lead artisan"),
                    "Machine_Tag": link("Machines", "Each batch uses one machine")
                    | {"label": "Machine"},
                    "Units_Scheduled": {"role": "quantity"},
                    "Units_Passed_QC": {"label": "Units passed QC", "role": "quantity"},
                    "Inspected_By": staff(
                        "Each batch is inspected by one staff member", label="Inspected by"
                    ),
                },
                icon="hammer",
            ),
            t(
                "Customers",
                "Customers",
                {
                    "Customer_Name": title(label="Customer name", unique=True),
                    "Phone_Or_Email": {"label": "Phone or email", "unique": True},
                    "Referred_By": link(
                        "Design partners", "A customer may be referred by one partner"
                    )
                    | {"label": "Referred by"},
                },
                icon="user",
            ),
            t(
                "Orders",
                "Customer_Orders",
                {
                    "Invoice_Number": key(label="Invoice number", role="title"),
                    "Customer_Name": link("Customers", "Each order is for one customer")
                    | {"label": "Customer", "required": True},
                    "Collection_Name": {**collection, "label": "Collection"},
                    "Product_Name": link("Products", "Each order is for one product")
                    | {"label": "Product", "required": True},
                    "Quantity": {"role": "quantity", "required": True},
                    "Discount_Pct": {"label": "Discount pct", "kind": "decimal"},
                    "Order_Status": {"role": "status"},
                },
                icon="receipt",
            ),
            t(
                "Credit sales",
                "Credit_Sales",
                {
                    "Credit_Ref": key(label="Credit ref", role="title"),
                    "Invoice_Number": link("Orders", "Each credit sale is for one order")
                    | {"label": "Order", "required": True},
                    "Customer_Name": link("Customers", "Each credit sale is to one customer")
                    | {"label": "Customer"},
                    "Credit_Plan_Type": {"label": "Credit plan type"},
                    "Credit_Officer": staff(
                        "Each credit sale has one credit officer", label="Credit officer"
                    ),
                    "Credit_Status": {"role": "status"},
                },
                icon="credit-card",
            ),
            t(
                "Repayments",
                "Credit_Repayments",
                {
                    "Receipt_Ref": key(label="Receipt ref", role="title"),
                    "Credit_Ref": link("Credit sales", "Each repayment is for one credit sale")
                    | {"label": "Credit sale", "required": True},
                    "Invoice_Number": link("Orders", "Each repayment is for one order")
                    | {"label": "Order"},
                    "Customer_Name": link("Customers", "Each repayment is from one customer")
                    | {"label": "Customer"},
                    "Installment_No": {"label": "Installment no", "kind": "text"},
                    "Verified_By": staff(
                        "Each repayment is verified by one staff member", label="Verified by"
                    ),
                    "Repayment_Status": {"role": "status"},
                },
                icon="banknote",
            ),
            t(
                "Campaigns",
                "Marketing_Campaigns",
                {
                    "Campaign_Name": title(label="Campaign name", unique=True),
                    "Promoted_Collection": {**collection, "label": "Promoted collection"},
                },
                icon="megaphone",
            ),
            t(
                "Design partners",
                "Design_Partners",
                {
                    "Full_Name": title(label="Full name", unique=True),
                    "Studio_Or_Handle": {"label": "Studio or handle", "unique": True},
                    "Partner_Role": {"kind": "text"},
                    "Featured_Collection": {**collection, "label": "Featured collection"},
                },
                icon="handshake",
            ),
        ],
    )


def checks(values: Path) -> dict:
    orders = sheet_rows(values, "Customer_Orders")
    credit = sheet_rows(values, "Credit_Sales")
    materials = sheet_rows(values, "Material_Inventory")
    collections = {r["Collection_Name"] for r in orders}
    done = lambda r: r["Order_Status"] not in ("Cancelled", "Returned")  # noqa: E731
    in_2026 = lambda r: r["Order_Date"].year == 2026  # noqa: E731
    december = lambda r: done(r) and r["Order_Date"].strftime("%Y-%m") == "2026-12"  # noqa: E731
    statuses = sorted({r["Order_Status"] for r in orders} - {"Cancelled", "Returned"})
    not_undone = {"field": "Order status", "op": "in", "value": statuses}
    owing = lambda r: r["Outstanding_Balance_NGN"] > 0  # noqa: E731
    debtors = grouped(credit, "Customer_Name", "Outstanding_Balance_NGN", owing, top=20)
    return {
        "renamed": {"Materials": {"Qty on hand": "Stock count"}},
        "totals": [
            {"table": "Orders", "field": "Net revenue", "value": total(orders, "Net_Revenue_NGN")},
            {"table": "Orders", "field": "Cogs total", "value": total(orders, "COGS_Total_NGN")},
            {
                "table": "Orders",
                "field": "Gross profit",
                "value": total(orders, "Gross_Profit_NGN"),
            },
            {
                "table": "Orders",
                "field": "Net revenue",
                "where": {"all": [not_undone]},
                "value": total(orders, "Net_Revenue_NGN", done),
            },
            {"table": "Orders", "field": "Balance due", "value": total(orders, "Balance_Due_NGN")},
            {
                "table": "Credit sales",
                "field": "Outstanding balance",
                "value": total(credit, "Outstanding_Balance_NGN"),
            },
            {
                "table": "Credit sales",
                "field": "Total collected",
                "value": total(credit, "Total_Collected_NGN"),
            },
            {
                "table": "Materials",
                "field": "Inventory value",
                "value": total(materials, "Inventory_Value_NGN"),
            },
        ],
        "stock": [
            {
                "table": "Materials",
                "key": "Material name",
                "values": {r["Material_Name"]: r["Qty_On_Hand"] for r in materials},
            }
        ],
        "ask": [
            {
                "q": "Who are my top 5 debtors?",
                "query": {
                    "table": "Credit sales",
                    "where": {"all": [{"field": "Outstanding balance", "op": "gt", "value": 0}]},
                    "group_by": [{"field": "Customer"}],
                    "measures": [{"agg": "sum", "field": "Outstanding balance"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 5,
                },
                "answer": debtors[:5],
                "ordered": True,
            },
            {
                "q": "What is my gross profit this year, leaving out cancelled and returned orders?",
                "query": {
                    "table": "Orders",
                    "where": {
                        "all": [
                            not_undone,
                            {"field": "Order date", "op": "in_period", "value": "this_year"},
                        ]
                    },
                    "measures": [
                        {"agg": "sum", "field": "Net revenue"},
                        {"agg": "sum", "field": "Gross profit"},
                    ],
                },
                "answer": [
                    [
                        total(orders, "Net_Revenue_NGN", lambda r: done(r) and in_2026(r)),
                        total(orders, "Gross_Profit_NGN", lambda r: done(r) and in_2026(r)),
                    ]
                ],
            },
            {
                "q": "How much is overdue?",
                "query": {
                    "table": "Credit sales",
                    "where": {"all": [{"field": "Credit status", "op": "eq", "value": "Overdue"}]},
                    "measures": [{"agg": "sum", "field": "Outstanding balance"}, {"agg": "count"}],
                },
                "answer": [
                    [
                        total(
                            credit,
                            "Outstanding_Balance_NGN",
                            lambda r: r["Credit_Status"] == "Overdue",
                        ),
                        sum(1 for r in credit if r["Credit_Status"] == "Overdue"),
                    ]
                ],
            },
            {
                "q": "What do I have outstanding in each aging bucket?",
                "query": {
                    "table": "Credit sales",
                    "group_by": [{"field": "Aging bucket"}],
                    "measures": [{"agg": "sum", "field": "Outstanding balance"}],
                },
                "answer": grouped(credit, "Aging_Bucket", "Outstanding_Balance_NGN"),
            },
            {
                "q": "How much did each collection bring in?",
                "query": {
                    "table": "Orders",
                    "where": {"all": [not_undone]},
                    "group_by": [{"field": "Collection"}],
                    "measures": [{"agg": "sum", "field": "Net revenue"}],
                },
                "answer": grouped(orders, "Collection_Name", "Net_Revenue_NGN", done),
            },
            {
                "q": "How much have customers paid on credit sales so far?",
                "query": {
                    "table": "Orders",
                    "where": {
                        "all": [
                            {"field": "Sale terms", "op": "eq", "value": "Credit / Installment"}
                        ]
                    },
                    "measures": [
                        {"agg": "sum", "field": "Net revenue"},
                        {"agg": "sum", "field": "Amount paid"},
                        {"agg": "sum", "field": "Balance due"},
                    ],
                },
                "answer": [
                    [
                        total(
                            orders,
                            "Net_Revenue_NGN",
                            lambda r: r["Sale_Terms"] == "Credit / Installment",
                        ),
                        total(
                            orders,
                            "Amount_Paid_NGN",
                            lambda r: r["Sale_Terms"] == "Credit / Installment",
                        ),
                        total(
                            orders,
                            "Balance_Due_NGN",
                            lambda r: r["Sale_Terms"] == "Credit / Installment",
                        ),
                    ]
                ],
            },
        ],
        "reports": {
            "sales_summary": {
                "table": "Orders",
                "period": "this_year",
                "rows": [
                    [m, v, n]
                    for (m, v), (_, n) in zip(
                        grouped(
                            orders,
                            lambda r: month(r["Order_Date"]),
                            "Net_Revenue_NGN",
                            lambda r: done(r) and in_2026(r),
                        ),
                        grouped(
                            orders,
                            lambda r: month(r["Order_Date"]),
                            None,
                            lambda r: done(r) and in_2026(r),
                            agg="count",
                        ),
                        strict=True,
                    )
                ],
            },
            "top_products": {
                "table": "Orders",
                "period": "this_month",
                "rows": grouped(orders, "Product_Name", "Net_Revenue_NGN", december, top=10),
                "ordered": True,
            },
            # Who owes you: what each customer still owes, biggest first.
            "who_owes_you": {
                "table": "Orders",
                "rows": grouped(
                    orders,
                    "Customer_Name",
                    "Balance_Due_NGN",
                    lambda r: r["Balance_Due_NGN"] > 0,
                    top=20,
                ),
                "ordered": True,
            },
            "stock_levels": {"table": "Materials"},
        },
        "new_records": new_records(values, collections),
        "known_gaps": [
            "Credit sales.Customer and Repayments.Customer/Order come from INDEX/MATCH "
            "lookups that return a linked record; links aren't filled from a link yet, so a "
            "new repayment's customer stays empty unless typed.",
        ],
    }


def new_records(values: Path, collections) -> list[dict]:
    products = {r["Product_Name"]: r for r in sheet_rows(values, "Furniture_Catalog")}
    customers = {r["Customer_Name"]: r for r in sheet_rows(values, "Customers")}
    credit = {r["Credit_Ref"]: r for r in sheet_rows(values, "Credit_Sales")}
    name = "Lekki L-Shape Boucle Sectional Sofa"
    p = products[name]
    buyer = "The George Boutique Hotel Ikoyi"
    c = customers[buyer]
    qty = 1
    price = Decimal(str(p["Trade_Showroom_Price_NGN"]))  # trade channel: the trade price
    net = qty * price
    cogs = qty * Decimal(str(p["Total_Unit_Cost_NGN"]))
    # A repayment on the one open credit sale with the most left to pay.
    open_ref, open_sale = max(
        ((k, r) for k, r in credit.items() if r["Outstanding_Balance_NGN"] > 0),
        key=lambda kv: kv[1]["Outstanding_Balance_NGN"],
    )
    paid = Decimal("100000")
    debtor = open_sale["Customer_Name"]
    return [
        {
            "table": "Orders",
            "values": {
                "Invoice number": "INV-79001",
                "Customer": buyer,
                "Collection": "Dec Festive Hosting & Luxury",
                "Product": name,
                "Order date": "2026-12-10",
                "Sales channel": "Trade & Hospitality Project",
                "Quantity": qty,
                "Discount pct": "0",
                "Payment method": "Bank Transfer (NIP)",
                "Order status": "Completed",
                # Typed in: their formulas don't fit a worked-out kind (LEFT, a SUMIF
                # inside an IF), so the owner types them (listed at review).
                "Sale terms": "Upfront Paid",
                "Amount paid": money(net),
            },
            "expect": {
                "Unit price": money(price),
                "Net revenue": money(net),
                "Cogs total": money(cogs),
                "Gross profit": money(net - cogs),
                "Balance due": "0",
            },
            "effects": [
                {
                    "table": "Products",
                    "key": "Product name",
                    "record": name,
                    "field": "Units sold",
                    "value": p["Units_Sold"] + qty,
                },
                {
                    "table": "Customers",
                    "key": "Customer name",
                    "record": buyer,
                    "field": "Total orders",
                    "value": c["Total_Orders"] + 1,
                },
                {
                    "table": "Customers",
                    "key": "Customer name",
                    "record": buyer,
                    "field": "Lifetime spend",
                    "value": money(Decimal(str(c["Lifetime_Spend_NGN"])) + net),
                },
            ],
        },
        {
            "table": "Repayments",
            "values": {
                "Receipt ref": "PMT-8901",
                "Credit sale": open_ref,
                "Payment date": "2026-12-10",
                "Installment amount": str(paid),
                "Installment no": "Extra payment",
                "Payment channel": "Showroom POS Card",
                "Verified by": "Hauwa Bello",
                "Repayment status": "Cleared",
            },
            "expect": {},
            "effects": [
                {
                    "table": "Credit sales",
                    "key": "Credit ref",
                    "record": open_ref,
                    "field": "Installments paid",
                    "value": money(Decimal(str(open_sale["Installments_Paid_NGN"])) + paid),
                },
                {
                    "table": "Credit sales",
                    "key": "Credit ref",
                    "record": open_ref,
                    "field": "Outstanding balance",
                    "value": money(
                        max(Decimal(0), Decimal(str(open_sale["Outstanding_Balance_NGN"])) - paid)
                    ),
                },
                {
                    "table": "Customers",
                    "key": "Customer name",
                    "record": debtor,
                    "field": "Open credit balance",
                    "value": money(
                        Decimal(str(customers[debtor]["Open_Credit_Balance_NGN"])) - paid
                    ),
                },
            ],
        },
    ]


def main() -> None:
    case_dir = CASES / SLUG
    src = case_dir / "files" / FILE
    values = recalculate(src)
    write_case(
        case_dir,
        title="TimberCraft furniture workshop (credit sales, formulas without saved results)",
        business={
            "name": "TimberCraft Living & Bespoke Furniture",
            "business_type": "other",
            "description": "A furniture workshop in Ajah with a showroom in Lekki Phase 1. We "
            "design collections, build them in production batches from timber and fabric we "
            "buy, and sell to homeowners, hotels and developers, upfront or on credit with "
            "deposits and installments.",
            "quick_facts": ["I sell on credit", "I keep stock"],
            "currency": "NGN",
        },
        files=[FILE],
        today=TODAY,
        design=design(values),
        values_file=values,
        checks=checks(values),
    )


if __name__ == "__main__":
    main()
