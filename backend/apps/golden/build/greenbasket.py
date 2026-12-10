"""GreenBasket: a neighbourhood grocery shop (Sola's workbook, formulas saved without results).

python -m apps.golden.build.greenbasket
"""

from pathlib import Path

from .expect import write_case
from .kit import (
    CASES,
    draft_table,
    grouped,
    key,
    link,
    month,
    proposal,
    recalculate,
    sheet_rows,
    title,
    total,
)

SLUG = "greenbasket"
FILE = "GreenBasket_Operations.xlsx"
TODAY = "2026-12-10"


def design(src: Path) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, sheet_rows(src, sheet), overrides, **kw)

    cycle = link("Sales cycles", "Each record belongs to one sales cycle")
    staff = lambda s: link("Staff", s)  # noqa: E731
    return proposal(
        "A neighbourhood grocery mini-mart selling provisions over the counter and by WhatsApp "
        "delivery, restocked from wholesale suppliers in monthly sales cycles.",
        [
            t(
                "Sales cycles",
                "Sales_Cycles",
                {
                    "Cycle_Code": key(label="Cycle code"),
                    "Cycle_Name": title(label="Cycle name", unique=True),
                    "Year": {"kind": "integer"},
                    "Store_Lead": staff("Each sales cycle is led by one staff member"),
                    "Target_Units_Planned": {"label": "Target units planned"},
                },
                icon="calendar",
            ),
            t(
                "Products",
                "Grocery_Products",
                {
                    "SKU_Code": key(label="SKU code"),
                    "Cycle_Name": {**cycle, "label": "Sales cycle"},
                    "Product_Name": title(label="Product name", unique=True),
                    "Inventory_Source_Item": link(
                        "Store inventory",
                        "Each product is drawn from one stock item",
                        label="Stock item",
                    ),
                    "Category_Lead": staff("Each product is looked after by one staff member")
                    | {"label": "Category lead"},
                    "Pack_Size": {"kind": "text"},
                    "Fast_Mover_Tier": {"kind": "enum", "options": ["A", "B"]},
                },
                icon="package",
            ),
            t(
                "Suppliers",
                "Wholesale_Suppliers",
                {
                    "Supplier_Name": title(label="Supplier name", unique=True),
                    "Contact_Email": {"label": "Contact email", "unique": True},
                    "Min_Order_NGN": {"label": "Minimum order"},
                },
                icon="truck",
            ),
            t(
                "Store inventory",
                "Store_Inventory",
                {
                    "Stock_Code": key(label="Stock code"),
                    "Supplier_Name": link("Suppliers", "Each stock item comes from one supplier")
                    | {"label": "Supplier"},
                    "Stock_Item_Name": title(label="Stock item name", unique=True),
                    "Qty_On_Hand": {"label": "Qty on hand", "role": "quantity"},
                },
                icon="warehouse",
            ),
            t(
                "Staff",
                "Shop_Staff",
                {
                    "Full_Name": title(label="Full name", unique=True),
                    "Role": {"kind": "text"},
                    "Assigned_Equipment_Tag": link(
                        "Equipment", "Each staff member is assigned one piece of equipment"
                    )
                    | {"label": "Assigned equipment"},
                    "Hourly_Wage_NGN": {"label": "Hourly wage"},
                },
                icon="users",
            ),
            t(
                "Equipment",
                "Shop_Equipment",
                {
                    "Equipment_Tag": key(label="Equipment tag", role="title"),
                    "Assigned_Staff": staff(
                        "Each piece of equipment is assigned to one staff member"
                    )
                    | {"label": "Assigned staff"},
                    "Operating_Hours_Logged": {"label": "Operating hours logged"},
                },
                icon="wrench",
            ),
            t(
                "Restocks",
                "Stock_Restocks",
                {
                    "Restock_Ref": key(label="Restock ref", role="title"),
                    "Product_Name": link("Products", "Each restock is of one product")
                    | {"label": "Product", "required": True},
                    "Cycle_Name": {**cycle, "label": "Sales cycle"},
                    "Receiving_Staff": staff("Each restock is received by one staff member")
                    | {"label": "Receiving staff"},
                    "Equipment_Tag": link("Equipment", "Each restock uses one piece of equipment")
                    | {"label": "Equipment"},
                    "Units_Ordered": {"role": "quantity"},
                    "Units_Accepted": {"role": "quantity"},
                    "Checked_By": staff("Each restock is checked by one staff member")
                    | {"label": "Checked by"},
                },
                icon="package-plus",
            ),
            t(
                "Customers",
                "Customers",
                {
                    "Customer_Name": title(label="Customer name", unique=True),
                    "Phone_Or_Email": {"label": "Phone or email", "unique": True},
                    "Referred_By": link("Partners", "A customer may be referred by one partner")
                    | {"label": "Referred by"},
                },
                icon="user",
            ),
            t(
                "Sales",
                "Customer_Sales",
                {
                    "Receipt_Number": key(label="Receipt number", role="title"),
                    "Customer_Name": link("Customers", "Each sale is to one customer")
                    | {"label": "Customer", "required": True},
                    "Cycle_Name": {**cycle, "label": "Sales cycle"},
                    "Product_Name": link("Products", "Each sale is of one product")
                    | {"label": "Product", "required": True},
                    "Quantity": {"role": "quantity", "required": True},
                    "Discount_Pct": {"label": "Discount pct", "kind": "decimal"},
                    "Order_Status": {"role": "status"},
                },
                icon="receipt",
            ),
            t(
                "Campaigns",
                "Advertisers",
                {
                    "Campaign_Name": title(label="Campaign name", unique=True),
                    "Promoted_Cycle": {**cycle, "label": "Promoted cycle"},
                },
                icon="megaphone",
            ),
            t(
                "Partners",
                "Collaborators",
                {
                    "Full_Name": title(label="Full name", unique=True),
                    "Handle_Or_Group": {"label": "Handle or group", "unique": True},
                    "Featured_Cycle": {**cycle, "label": "Featured cycle"},
                },
                icon="handshake",
            ),
        ],
    )


def checks(values: Path) -> dict:
    sales = sheet_rows(values, "Customer_Sales")
    products = {r["Product_Name"]: r for r in sheet_rows(values, "Grocery_Products")}
    inventory = sheet_rows(values, "Store_Inventory")
    done = lambda r: r["Order_Status"] not in ("Cancelled", "Returned")  # noqa: E731
    in_2026 = lambda r: r["Sale_Date"].year == 2026  # noqa: E731
    december = lambda r: done(r) and r["Sale_Date"].strftime("%Y-%m") == "2026-12"  # noqa: E731
    # The query language has no "not one of", so "leave out cancelled and returned" is
    # "one of the other statuses".
    statuses = sorted({r["Order_Status"] for r in sales} - {"Cancelled", "Returned"})
    not_undone = {"field": "Order status", "op": "in", "value": statuses}
    return {
        "renamed": {"Store inventory": {"Qty on hand": "Stock count"}},
        "totals": [
            {"table": "Sales", "field": "Net revenue", "value": total(sales, "Net_Revenue_NGN")},
            {
                "table": "Sales",
                "field": "Net revenue",
                "where": {"all": [not_undone]},
                "value": total(sales, "Net_Revenue_NGN", done),
            },
            {
                "table": "Sales",
                "field": "Gross profit",
                "where": {"all": [not_undone]},
                "value": total(sales, "Gross_Profit_NGN", done),
            },
            {"table": "Sales", "field": "Cogs total", "value": total(sales, "COGS_Total_NGN")},
            {
                "table": "Restocks",
                "field": "Restock cost",
                "value": total(sheet_rows(values, "Stock_Restocks"), "Restock_Cost_NGN"),
            },
            {
                "table": "Store inventory",
                "field": "Inventory value",
                "value": total(inventory, "Inventory_Value_NGN"),
            },
        ],
        # Right after activation, stock on hand is the count in the file (ADR-29): the
        # restocks and sales in the file happened before that count.
        "stock": [
            {
                "table": "Store inventory",
                "key": "Stock item name",
                "values": {r["Stock_Item_Name"]: r["Qty_On_Hand"] for r in inventory},
            }
        ],
        "ask": [
            {
                "q": "How much have I sold, leaving out cancelled and returned orders?",
                "query": {
                    "table": "Sales",
                    "where": {"all": [not_undone]},
                    "measures": [{"agg": "sum", "field": "Net revenue"}],
                },
                "answer": [[total(sales, "Net_Revenue_NGN", done)]],
            },
            {
                "q": "Who are my top 5 customers by spending?",
                "query": {
                    "table": "Sales",
                    "where": {"all": [not_undone]},
                    "group_by": [{"field": "Customer"}],
                    "measures": [{"agg": "sum", "field": "Net revenue"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 5,
                },
                "answer": grouped(sales, "Customer_Name", "Net_Revenue_NGN", done, top=5),
                "ordered": True,
            },
            {
                "q": "What were my sales each month this year?",
                "query": {
                    "table": "Sales",
                    "where": {
                        "all": [
                            not_undone,
                            {"field": "Sale date", "op": "in_period", "value": "this_year"},
                        ]
                    },
                    "group_by": [{"field": "Sale date", "bucket": "month"}],
                    "measures": [{"agg": "sum", "field": "Net revenue"}],
                },
                "answer": grouped(
                    sales,
                    lambda r: month(r["Sale_Date"]),
                    "Net_Revenue_NGN",
                    lambda r: done(r) and in_2026(r),
                ),
            },
            {
                "q": "Which 7 products sold the most units?",
                "query": {
                    "table": "Sales",
                    "where": {"all": [not_undone]},
                    "group_by": [{"field": "Product"}],
                    "measures": [{"agg": "sum", "field": "Quantity"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 7,
                },
                "answer": grouped(sales, "Product_Name", "Quantity", done, top=7),
                "ordered": False,  # all seven sold 11 units
            },
            {
                "q": "What is my gross profit by product category?",
                "query": {
                    "table": "Sales",
                    "where": {"all": [not_undone]},
                    "group_by": [{"field": "Category", "via": ["Product"]}],
                    "measures": [{"agg": "sum", "field": "Gross profit"}],
                },
                "answer": grouped(
                    sales,
                    lambda r: products[r["Product_Name"]]["Category"],
                    "Gross_Profit_NGN",
                    done,
                ),
            },
            {
                "q": "How many stock items need reordering?",
                "query": {
                    "table": "Store inventory",
                    "where": {
                        "all": [{"field": "Stock status", "op": "eq", "value": "Reorder Needed"}]
                    },
                    "measures": [{"agg": "count"}],
                },
                "answer": [[sum(1 for r in inventory if r["Stock_Status"] == "Reorder Needed")]],
            },
        ],
        "reports": {
            "sales_summary": {
                "table": "Sales",
                "period": "this_year",
                "rows": [
                    [m, v, n]
                    for (m, v), (_, n) in zip(
                        grouped(
                            sales,
                            lambda r: month(r["Sale_Date"]),
                            "Net_Revenue_NGN",
                            lambda r: done(r) and in_2026(r),
                        ),
                        grouped(
                            sales,
                            lambda r: month(r["Sale_Date"]),
                            None,
                            lambda r: done(r) and in_2026(r),
                            agg="count",
                        ),
                        strict=True,
                    )
                ],
            },
            "top_products": {
                "table": "Sales",
                "period": "this_month",
                "rows": grouped(sales, "Product_Name", "Net_Revenue_NGN", december, top=10),
                "ordered": True,
            },
            "stock_levels": {"table": "Store inventory"},
        },
        "no_reports": ["who_owes_you"],
        "new_records": new_records(values),
    }


def new_records(values: Path) -> list[dict]:
    """A bulk sale and a restock typed in after activation, and what they must change."""
    from decimal import Decimal

    from .kit import money

    products = {r["Product_Name"]: r for r in sheet_rows(values, "Grocery_Products")}
    inventory = {r["Stock_Item_Name"]: r for r in sheet_rows(values, "Store_Inventory")}
    customers = {r["Customer_Name"]: r for r in sheet_rows(values, "Customers")}
    name = "Mama Gold Parboiled Rice (50kg Bag)"
    p = products[name]
    stock = inventory[p["Inventory_Source_Item"]]
    buyer = "Mama Cass Kitchen & Buka"
    c = customers[buyer]
    qty, discount = 2, Decimal("0.05")
    price = Decimal(str(p["Wholesale_Price_NGN"]))  # bulk channel: the wholesale price
    net = qty * price * (1 - discount)
    cogs = qty * Decimal(str(p["Total_Unit_Cost_NGN"]))
    return [
        {
            "table": "Sales",
            "values": {
                "Receipt number": "SAL-99001",
                "Customer": buyer,
                "Sales cycle": "Dec Festive & Christmas Hampers",
                "Product": name,
                "Sale date": "2026-12-10",
                "Sales channel": "Caterer & Office Bulk",
                "Quantity": qty,
                "Discount pct": str(discount),
                "Payment method": "Cash Naira",
                "Order status": "Completed",
            },
            "expect": {
                "Unit price": money(price),
                "Net revenue": money(net),
                "Cogs total": money(cogs),
                "Gross profit": money(net - cogs),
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
                    "table": "Products",
                    "key": "Product name",
                    "record": name,
                    "field": "Current shelf stock",
                    "value": p["Current_Shelf_Stock"] - qty,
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
                {
                    "table": "Store inventory",
                    "key": "Stock item name",
                    "record": stock["Stock_Item_Name"],
                    "field": "In stock",
                    "value": stock["Qty_On_Hand"] - qty,
                },
            ],
        },
        {
            "table": "Restocks",
            "values": {
                "Restock ref": "RST-9901",
                "Product": name,
                "Sales cycle": "Dec Festive & Christmas Hampers",
                "Receiving staff": "Ibrahim Musa",
                "Equipment": "GB-SCL-02",
                "Order date": "2026-12-09",
                "Received date": "2026-12-10",
                "Units ordered": 12,
                "Units accepted": 10,
                "Checked by": "Kemi Balogun",
                "Restock status": "Shelved",
            },
            "expect": {
                "Damaged expired units": 2,
                "Restock cost": money(12 * Decimal(str(p["Total_Unit_Cost_NGN"]))),
            },
            "effects": [
                {
                    "table": "Products",
                    "key": "Product name",
                    "record": name,
                    "field": "Units restocked",
                    "value": p["Units_Restocked"] + 10,
                },
                # After the sale above (-2) and this restock (+10, what was accepted).
                {
                    "table": "Store inventory",
                    "key": "Stock item name",
                    "record": stock["Stock_Item_Name"],
                    "field": "In stock",
                    "value": stock["Qty_On_Hand"] - qty + 10,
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
        title="GreenBasket groceries (Sola's workbook: 11 sheets, stock, wholesale prices)",
        business={
            "name": "GreenBasket Neighbourhood Groceries",
            "business_type": "retail_shop",
            "description": "A mini-mart in Sangotedo/Ajah selling groceries and provisions over "
            "the counter and by WhatsApp delivery. We restock from wholesale suppliers in "
            "monthly sales cycles and run local promos with community partners.",
            "quick_facts": ["I keep stock", "I deliver to customers"],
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
