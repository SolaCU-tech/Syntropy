"""OtessChips: a student's plantain chips preorder list, the messiest file we have.

One sheet, kept by hand: names, rooms, how many packs, what kind ("ripe", "1 ripe 1
unripe", "jar. 6800") and an unnamed column of payment codes ("p" paid, "un" unpaid). Two
unlabelled =SUM rows add up the packs of each batch (one of them only some rows), and a
short list of names and counts with no header sits apart in columns I-J. The owner's own
words explain the codes.

What the case checks is the reading of the file, not perfection: the =SUM rows are totals,
never orders; the side list is a list of its own, never columns of the orders; the codes
show as Paid and Unpaid; "5 ripe 5 unripe" and "all ripe" are read as numbers of each; the orders get record numbers as their names (nothing else tells
them apart); and no stock report is made from a table of orders. The recorded design is
what a design that follows the prompt's rules returns (written by hand, then replayed).

python -m apps.golden.build.preorder
"""

from .expect import write_case
from .kit import CASES, link, proposal, title

SLUG = "preorder"
FILE = "PREORDER.xlsx"
SHEET = "Sheet1"
TOTALS_ROWS = (18, 40)  # =SUM(C2:C17) and =SUM(C23:C39)
LABELS = {"p": "Paid", "un": "Unpaid"}
# What each order says, read by hand; "ripe" and "all ripe" are the whole NUMBER.
KINDS = {"1 ripe 1 unripe": (1, 1), "5 ripe 5 unripe": (5, 5), "2 ripe 1 unripe": (2, 1)}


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
    sheet = {"source_file": FILE, "source_sheet": SHEET}
    total = {"count_total_column": "NUMBER"}
    out = proposal(
        "A small plantain chips business taking preorders: who ordered, their room, how many "
        "packs, ripe or unripe (or a jar), and whether they paid.",
        [
            {
                "label": "Customers",
                **sheet,
                "one_record_per": "distinct_title",
                "icon": "users",
                "starter_reports": [],
                "fields": [_field("Name", "text", "NAME") | title()],
            },
            {
                "label": "Preorders",
                **sheet,
                "one_record_per": "row",
                "icon": "shopping-bag",
                "starter_reports": [],
                "fields": [
                    _field("Customer", "link", "NAME", required=True)
                    | link("Customers", "Each preorder is from one customer"),
                    _field("Room", "text", "ROOM"),
                    _field("Packs", "integer", "NUMBER", role="quantity"),
                    _field("Order details", "text", "ORDER"),
                    _field("Ripe", "integer", "ORDER", count_word="ripe") | total,
                    _field("Unripe", "integer", "ORDER", count_word="unripe") | total,
                    _field(
                        "Payment",
                        "enum",
                        "Column 5",
                        role="status",
                        options=["p", "un"],
                        option_labels=[{"value": k, "label": v} for k, v in LABELS.items()],
                    ),
                ],
            },
        ],
    )
    out["left_out_sheets"] = [
        f"{SHEET} (columns I-J): a short side list of names and counts with no header; "
        "it isn't clear what it tracks."
    ]
    return out


def rows() -> dict[str, list[dict]]:
    from openpyxl import load_workbook

    ws = load_workbook(CASES / SLUG / "files" / FILE, data_only=True)[SHEET]
    out = []
    for n, row in enumerate(ws.iter_rows(min_row=2, max_col=5, values_only=True), start=2):
        if n in TOTALS_ROWS or not any(v not in (None, "") for v in row):
            continue
        name, room, number, order, paid = row
        ripe, unripe = KINDS.get(order, (None, None))
        if order in ("ripe", "all ripe"):
            ripe, unripe = number, 0
        out.append(
            {
                "#row": n,
                "NAME": name,
                "ROOM": room,
                "NUMBER": number,
                "ORDER": order,
                "Ripe": ripe,
                "Unripe": unripe,
                "Column 5": LABELS[str(paid).strip().lower()],
            }
        )
    customers, seen = [], set()
    for r in out:
        if r["NAME"].casefold() not in seen:  # "me" and "ME" are one customer
            seen.add(r["NAME"].casefold())
            customers.append({"NAME": r["NAME"]})
    return {"Preorders": out, "Customers": customers}


def main() -> None:
    found = rows()
    orders = found["Preorders"]
    write_case(
        CASES / SLUG,
        title="OtessChips preorders (hand-kept list, =SUM rows, side list, p/un codes)",
        business={
            "name": "OtessChips",
            "business_type": "restaurant",
            "description": "I sell plantain chips to students on campus by preorder. People "
            "order ripe or unripe chips (or a mix), some buy a jar. I note their room, how "
            "many packs, and p for paid or un for unpaid. The "
            "short list on the right is separate from the preorders, leave it out.",
            "quick_facts": [],
            "currency": "NGN",
        },
        files=[FILE],
        today="2026-12-20",
        design=design(),
        rows=found,
        checks={
            "review": {
                "must": [
                    {
                        "kind": "possible_duplicate",
                        "table": "Customers",
                        "field": "Name",
                        "message": "'Iyin' and 'iyinnnnnnn girl'",
                        "choice": "keep",
                        "why": "A fair question on a hand-kept list: they may be one person.",
                    }
                ]
            },
            "totals": [
                {
                    "table": "Preorders",
                    "field": "Packs",
                    "value": sum(r["NUMBER"] or 0 for r in orders),
                    "agg": "sum",
                }
            ],
            "reports": {},
            "no_reports": ["stock_levels", "sales_summary", "top_products", "who_owes"],
        },
    )


if __name__ == "__main__":
    main()
