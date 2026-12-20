"""SwiftRoute Haulage: clients on contract rates, trucks, drivers, deliveries and payments.

Written by a program, so the formulas have no saved results (Syntropy works every cell out
itself). Waybill numbers with leading zeros (000123) kept as text, plate numbers with
spaces and dashes, distances with halves, INDEX/MATCH rate lookups, ROUND, and balances
that count only delivered trips.

python -m apps.golden.build.logistics
"""

import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .expect import write_case
from .kit import (
    CASES,
    draft_table,
    grouped,
    key,
    link,
    money,
    proposal,
    recalculate,
    same_as_spreadsheet,
    sheet_rows_at,
    title,
    total,
    write_workbook,
)

SLUG = "logistics"
FILE = "SwiftRoute_Haulage.xlsx"
TODAY = date(2026, 12, 10)

CLIENTS = [
    ("CL-001", "Dangote Cement Depot Ikeja", 950, 30),
    ("CL-002", "Chi Farms Ijebu-Ode", 780, 14),
    ("CL-003", "Jumia Fulfilment Centre", 1100, 7),
    ("CL-004", "Nestlé Agbara Plant", 1025, 30),
    ("CL-005", "Mama Put Foods Ltd", 650, 0),
    ("CL-006", "Aba Textile Mills", 880, 21),
]
VEHICLES = [
    ("LND-482-XA", "Tipper truck", 20.0),
    ("KJA 117 BC", "Box truck", 5.5),
    ("APP-903-EK", "Flatbed", 30.0),
    ("LSR 552 AA", "Refrigerated van", 3.5),
    ("EKY-210-FD", "Box truck", 7.5),
]
DRIVERS = [
    ("Musa Garba", "08031112233", "LAG-DL-118230"),
    ("Chukwuma Obi", "08055566677", "LAG-DL-220981"),
    ("Tayo Akande", "07069998811", "OGN-DL-009812"),
    ("Femi Bakare", "09012344321", "LAG-DL-332019"),
]
ROUTES = [
    ("Apapa", "Ikeja"),
    ("Ikeja", "Abeokuta"),
    ("Agbara", "Lekki"),
    ("Ota", "Ibadan"),
    ("Apapa", "Ijebu-Ode"),
    ("Ikorodu", "Sagamu"),
    ("Lekki", "Epe"),
    ("Badagry", "Apapa"),
]


def data():
    rng = random.Random(77_2026)
    deliveries = []
    for i in range(90):
        r = i + 2
        client = rng.choice(CLIENTS)
        plate = rng.choice(VEHICLES)[0]
        status = rng.choices(["Delivered", "In transit", "Cancelled"], [85, 8, 7])[0]
        km = Decimal(rng.randrange(30, 260)) + (Decimal("0.5") if rng.random() < 0.3 else 0)
        deliveries.append(
            [
                f"{120 + i * 3:06d}",
                date(2026, 6, 1) + timedelta(days=rng.randint(0, 192)),
                client[1],
                plate,
                rng.choice(DRIVERS)[0],
                *rng.choice(ROUTES),
                float(km),
                f"=INDEX(Clients!$C$2:$C${len(CLIENTS) + 1},MATCH(C{r},Clients!$B$2:$B${len(CLIENTS) + 1},0))",
                f"=ROUND(H{r}*I{r},0)",
                rng.randrange(20, 140) * 500,
                f"=J{r}-K{r}",
                status,
            ]
        )
    payments = []
    for i in range(30):
        client = rng.choice(CLIENTS)
        payments.append(
            [
                f"PAY-{9001 + i}",
                date(2026, 6, 20) + timedelta(days=rng.randint(0, 170)),
                client[1],
                rng.randrange(40, 400) * 1000,
                rng.choice(["Bank transfer", "Cheque", "Cash"]),
            ]
        )
    payments.sort(key=lambda p: p[1])
    return deliveries, payments


CLIENT_HEADERS = [
    "Client_Code",
    "Client_Name",
    "Rate_Per_Km_NGN",
    "Credit_Days",
    "Total_Billed_NGN",
    "Total_Paid_NGN",
    "Balance_NGN",
]
VEHICLE_HEADERS = ["Plate_No", "Vehicle_Type", "Capacity_Tonnes", "Trips", "Km_Delivered"]
DRIVER_HEADERS = ["Driver_Name", "Phone", "Licence_No", "Trips_Driven"]
DELIVERY_HEADERS = [
    "Waybill_No",
    "Pickup_Date",
    "Client",
    "Plate_No",
    "Driver",
    "Origin",
    "Destination",
    "Distance_Km",
    "Rate_NGN",
    "Charge_NGN",
    "Fuel_Cost_NGN",
    "Margin_NGN",
    "Status",
]
PAYMENT_HEADERS = ["Payment_Ref", "Payment_Date", "Client", "Amount_NGN", "Channel"]


def build_sheets(deliveries, payments):
    nd, npay = len(deliveries) + 1, len(payments) + 1
    d = lambda c: f"Deliveries!${c}$2:${c}${nd}"  # noqa: E731
    p = lambda c: f"Payments!${c}$2:${c}${npay}"  # noqa: E731
    return {
        "Clients": {
            "headers": CLIENT_HEADERS,
            "rows": [
                list(c)
                + [
                    f'=SUMIFS({d("J")},{d("C")},B{r},{d("M")},"<>Cancelled")',
                    f"=SUMIF({p('C')},B{r},{p('D')})",
                    f"=E{r}-F{r}",
                ]
                for r, c in enumerate(CLIENTS, 2)
            ],
        },
        "Vehicles": {
            "headers": VEHICLE_HEADERS,
            "rows": [
                list(v)
                + [
                    f"=COUNTIF({d('D')},A{r})",
                    f'=SUMIFS({d("H")},{d("D")},A{r},{d("M")},"Delivered")',
                ]
                for r, v in enumerate(VEHICLES, 2)
            ],
        },
        "Drivers": {
            "headers": DRIVER_HEADERS,
            "text": ["Phone"],
            "rows": [list(x) + [f"=COUNTIF({d('E')},A{r})"] for r, x in enumerate(DRIVERS, 2)],
        },
        "Deliveries": {"headers": DELIVERY_HEADERS, "text": ["Waybill_No"], "rows": deliveries},
        "Payments": {"headers": PAYMENT_HEADERS, "rows": payments},
    }


def worked_out(deliveries, payments):
    rates = {c[1]: c[2] for c in CLIENTS}
    d_rows = []
    for x in deliveries:
        km, rate = Decimal(str(x[7])), rates[x[2]]
        charge = int((km * rate).quantize(Decimal(1), ROUND_HALF_UP))
        d_rows.append(
            dict(
                zip(
                    DELIVERY_HEADERS,
                    [*x[:8], rate, charge, x[10], charge - x[10], x[12]],
                    strict=True,
                )
            )
        )
    p_rows = [dict(zip(PAYMENT_HEADERS, x, strict=True)) for x in payments]
    c_rows = []
    for c in CLIENTS:
        billed = sum(
            r["Charge_NGN"] for r in d_rows if r["Client"] == c[1] and r["Status"] != "Cancelled"
        )
        paid = sum(r["Amount_NGN"] for r in p_rows if r["Client"] == c[1])
        c_rows.append(dict(zip(CLIENT_HEADERS, [*c, billed, paid, billed - paid], strict=True)))
    v_rows = [
        dict(
            zip(
                VEHICLE_HEADERS,
                [
                    *v,
                    sum(1 for r in d_rows if r["Plate_No"] == v[0]),
                    sum(
                        Decimal(str(r["Distance_Km"]))
                        for r in d_rows
                        if r["Plate_No"] == v[0] and r["Status"] == "Delivered"
                    ),
                ],
                strict=True,
            )
        )
        for v in VEHICLES
    ]
    dr_rows = [
        dict(zip(DRIVER_HEADERS, [*x, sum(1 for r in d_rows if r["Driver"] == x[0])], strict=True))
        for x in DRIVERS
    ]
    return {
        "Clients": c_rows,
        "Vehicles": v_rows,
        "Drivers": dr_rows,
        "Deliveries": d_rows,
        "Payments": p_rows,
    }


def design(rows) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, rows[sheet], overrides, **kw)

    return proposal(
        "A haulage company that moves goods for contract clients at a rate per kilometre, "
        "with its own trucks and drivers, and tracks what each client owes.",
        [
            t(
                "Clients",
                "Clients",
                {
                    "Client_Code": key(label="Client code"),
                    "Client_Name": title(label="Client name", unique=True),
                    "Rate_Per_Km_NGN": {"label": "Rate per km", "kind": "money", "role": "money"},
                    "Total_Billed_NGN": {"label": "Total billed"},
                    "Total_Paid_NGN": {"label": "Total paid"},
                    "Balance_NGN": {"label": "Balance"},
                },
                icon="building",
            ),
            t(
                "Vehicles",
                "Vehicles",
                {
                    "Plate_No": key(label="Plate no", role="title"),
                    "Vehicle_Type": {
                        "kind": "enum",
                        "options": ["Tipper truck", "Box truck", "Flatbed"],
                    },
                    "Capacity_Tonnes": {"kind": "decimal"},
                    "Km_Delivered": {"label": "Km delivered", "kind": "decimal"},
                },
                icon="truck",
            ),
            t(
                "Drivers",
                "Drivers",
                {
                    "Driver_Name": title(label="Driver name", unique=True),
                    "Phone": {"kind": "text", "unique": True},
                    "Licence_No": key(label="Licence no"),
                },
                icon="id-card",
            ),
            t(
                "Deliveries",
                "Deliveries",
                {
                    "Waybill_No": key(label="Waybill no", role="title"),
                    "Pickup_Date": {"label": "Pickup date", "required": True},
                    "Client": link("Clients", "Each delivery is for one client")
                    | {"required": True},
                    "Plate_No": link("Vehicles", "Each delivery uses one vehicle")
                    | {"label": "Vehicle"},
                    "Driver": link("Drivers", "Each delivery has one driver"),
                    "Origin": {"kind": "text"},
                    "Destination": {"kind": "text"},
                    "Distance_Km": {"label": "Distance km", "kind": "decimal", "role": "quantity"},
                    "Rate_NGN": {"label": "Rate", "kind": "money", "role": "money"},
                    "Status": {"role": "status"},
                },
                icon="route",
            ),
            t(
                "Payments",
                "Payments",
                {
                    "Payment_Ref": key(label="Payment ref", role="title"),
                    "Client": link("Clients", "Each payment is from one client")
                    | {"required": True},
                    "Payment_Date": {"label": "Payment date"},
                    "Amount_NGN": {"label": "Amount"},
                },
                icon="banknote",
            ),
        ],
    )


def checks(rows) -> dict:
    d = rows["Deliveries"]
    billed = lambda r: r["Status"] != "Cancelled"  # noqa: E731
    delivered = lambda r: r["Status"] == "Delivered"  # noqa: E731
    client = next(c for c in rows["Clients"] if c["Client_Code"] == "CL-003")
    van = next(v for v in rows["Vehicles"] if v["Plate_No"] == "KJA 117 BC")
    km = Decimal("142.5")
    charge = (km * client["Rate_Per_Km_NGN"]).quantize(Decimal(1), ROUND_HALF_UP)
    return {
        "totals": [
            {"table": "Deliveries", "field": "Charge", "value": total(d, "Charge_NGN")},
            {"table": "Deliveries", "field": "Margin", "value": total(d, "Margin_NGN")},
            {
                "table": "Clients",
                "field": "Balance",
                "value": total(rows["Clients"], "Balance_NGN"),
            },
            {
                "table": "Payments",
                "field": "Amount",
                "value": total(rows["Payments"], "Amount_NGN"),
            },
        ],
        "ask": [
            {
                "q": "How much has each client been billed, leaving out cancelled trips?",
                "query": {
                    "table": "Deliveries",
                    "where": {
                        "all": [
                            {"field": "Status", "op": "in", "value": ["Delivered", "In transit"]}
                        ]
                    },
                    "group_by": [{"field": "Client"}],
                    "measures": [{"agg": "sum", "field": "Charge"}],
                },
                "answer": grouped(d, "Client", "Charge_NGN", billed),
            },
            {
                "q": "Which truck made the most money after fuel?",
                "query": {
                    "table": "Deliveries",
                    "where": {"all": [{"field": "Status", "op": "eq", "value": "Delivered"}]},
                    "group_by": [{"field": "Vehicle"}],
                    "measures": [{"agg": "sum", "field": "Margin"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 1,
                },
                "answer": grouped(d, "Plate_No", "Margin_NGN", delivered, top=1),
                "ordered": True,
            },
            {
                "q": "What did I bill each month?",
                "query": {
                    "table": "Deliveries",
                    "where": {
                        "all": [
                            {"field": "Status", "op": "in", "value": ["Delivered", "In transit"]}
                        ]
                    },
                    "group_by": [{"field": "Pickup date", "bucket": "month"}],
                    "measures": [{"agg": "sum", "field": "Charge"}],
                },
                "answer": grouped(
                    d, lambda r: r["Pickup_Date"].replace(day=1).isoformat(), "Charge_NGN", billed
                ),
            },
            {
                "q": "Which clients owe me money?",
                "query": {
                    "table": "Clients",
                    "where": {"all": [{"field": "Balance", "op": "gt", "value": 0}]},
                    "select": [{"field": "Client name"}, {"field": "Balance"}],
                    "order_by": [{"by": "s1", "dir": "desc"}],
                },
                "answer": [
                    [c["Client_Name"], money(c["Balance_NGN"])]
                    for c in sorted(rows["Clients"], key=lambda c: -c["Balance_NGN"])
                    if c["Balance_NGN"] > 0
                ],
                "ordered": True,
            },
        ],
        "new_records": [
            {
                "table": "Deliveries",
                "values": {
                    "Waybill no": "000999",
                    "Pickup date": TODAY.isoformat(),
                    "Client": client["Client_Name"],
                    "Vehicle": "KJA 117 BC",
                    "Driver": "Tayo Akande",
                    "Origin": "Apapa",
                    "Destination": "Ikeja",
                    "Distance km": str(km),
                    "Fuel cost": "45000",
                    "Status": "Delivered",
                },
                "expect": {
                    "Waybill no": "000999",
                    "Rate": money(client["Rate_Per_Km_NGN"]),
                    "Charge": money(charge),
                    "Margin": money(charge - 45000),
                },
                "effects": [
                    {
                        "table": "Clients",
                        "key": "Client code",
                        "record": "CL-003",
                        "field": "Total billed",
                        "value": money(client["Total_Billed_NGN"] + charge),
                    },
                    {
                        "table": "Clients",
                        "key": "Client code",
                        "record": "CL-003",
                        "field": "Balance",
                        "value": money(client["Balance_NGN"] + charge),
                    },
                    {
                        "table": "Vehicles",
                        "key": "Plate no",
                        "record": "KJA 117 BC",
                        "field": "Trips",
                        "value": van["Trips"] + 1,
                    },
                    {
                        "table": "Vehicles",
                        "key": "Plate no",
                        "record": "KJA 117 BC",
                        "field": "Km delivered",
                        "value": str(van["Km_Delivered"] + km),
                    },
                ],
            }
        ],
    }


def main() -> None:
    case_dir = CASES / SLUG
    deliveries, payments = data()
    path = write_workbook(case_dir / "files" / FILE, build_sheets(deliveries, payments))
    rows = worked_out(deliveries, payments)
    check = recalculate(path)  # only to check the Python values; the file keeps no results
    for sheet in rows:
        same_as_spreadsheet(rows[sheet], sheet_rows_at(check, sheet, 1, len(rows[sheet])), sheet)
    write_case(
        case_dir,
        title="SwiftRoute Haulage (formulas without saved results, leading-zero waybills)",
        business={
            "name": "SwiftRoute Haulage",
            "business_type": "services",
            "description": "We move goods around Lagos and Ogun for contract clients. Each "
            "client has a rate per kilometre; we bill each delivery and clients pay us later, "
            "so I track trips per truck, fuel, margins and what each client owes.",
            "quick_facts": ["Clients pay later"],
            "currency": "NGN",
        },
        files=[FILE],
        today=TODAY.isoformat(),
        design=design(rows),
        rows=rows,
        checks=checks(rows),
    )


if __name__ == "__main__":
    main()
