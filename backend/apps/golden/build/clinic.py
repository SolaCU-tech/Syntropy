"""Sunrise Family Clinic: patients, services, doctors and a visit log with balances owed.

A workbook saved by Excel *with* formula results (LibreOffice recalculates and saves it), a
title above the visit log's header, a TOTAL row under it, phone numbers with a leading 0,
dates typed as text on some rows, names with stray spaces, and patients identified by code.

python -m apps.golden.build.clinic
"""

import random
import shutil
from datetime import date, timedelta
from decimal import Decimal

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

SLUG = "clinic"
FILE = "Sunrise_Clinic_2026.xlsx"
TODAY = date(2026, 12, 10)
VISITS = 120
FIRST = 4  # the visit log's first data row (a title and a blank row above the header)

SERVICES = [
    ("SV-01", "General consultation", "Consultation", 15000),
    ("SV-02", "Specialist consultation", "Consultation", 30000),
    ("SV-03", "Malaria test (RDT)", "Laboratory", 4500),
    ("SV-04", "Full blood count", "Laboratory", 8000),
    ("SV-05", "Urinalysis", "Laboratory", 3500),
    ("SV-06", "Typhoid (Widal) test", "Laboratory", 5000),
    ("SV-07", "Antenatal visit", "Maternity", 12000),
    ("SV-08", "Wound dressing", "Procedure", 6500),
    ("SV-09", "Injection administration", "Procedure", 2500),
    ("SV-10", "Ultrasound scan", "Imaging", 18000),
]
DOCTORS = [
    ("Dr. Funmi Adebayo", "Family Medicine"),
    ("Dr. Emeka Obi", "Internal Medicine"),
    ("Dr. Halima Sani", "Obstetrics"),
    ("Nurse Grace Udo", "Nursing"),
]
FIRST_NAMES = [
    "Adaeze",
    "Bola",
    "Chidi",
    "Damilola",
    "Efe",
    "Folake",
    "Gbenga",
    "Hauwa",
    "Ifeanyi",
    "Jide",
    "Kemi",
    "Lanre",
    "Musa",
    "Ngozi",
    "Obinna",
    "Patience",
    "Rotimi",
    "Sade",
    "Tunde",
    "Uche",
    "Victoria",
    "Wale",
    "Yemi",
    "Zainab",
]
LAST_NAMES = [
    "Okafor",
    "Adeyemi",
    "Bello",
    "Eze",
    "Ogunleye",
    "Nwosu",
    "Ibrahim",
    "Balogun",
    "Okon",
    "Danjuma",
]
HMOS = ["AXA Mansard", "Hygeia", "Reliance HMO", None]


def data():
    rng = random.Random(2026_12_10)
    patients = []
    for i in range(1, 41):
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        while any(p[1] == name for p in patients):
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        phone = (
            "0"
            + rng.choice(["803", "805", "806", "813", "703", "706", "908"])
            + "".join(str(rng.randint(0, 9)) for _ in range(7))
        )
        patients.append(
            [
                f"P-{i:04d}",
                name + ("  " if i % 11 == 5 else ""),  # stray spaces, as typed
                phone,
                date(1950, 1, 1) + timedelta(days=rng.randint(0, 25000)),
                rng.choice(["Female", "Male"]),
                rng.choice(HMOS),
                date(2024, 1, 1) + timedelta(days=rng.randint(0, 700)),
            ]
        )
    visits = []
    for i in range(VISITS):
        r = FIRST + i
        patient = rng.choice(patients)
        service = rng.choice(SERVICES)
        doctor = rng.choice(DOCTORS)[0]
        if service[2] == "Maternity":
            doctor = "Dr. Halima Sani"
        when = date(2026, 1, 3) + timedelta(days=rng.randint(0, 340))
        qty = rng.choice([1, 1, 1, 1, 2, 3]) if service[2] in ("Procedure",) else 1
        status = rng.choices(["Completed", "Cancelled", "No-show"], [90, 6, 4])[0]
        amount = service[3] * qty
        if status != "Completed":
            paid = 0
        else:
            paid = rng.choices([amount, 0, amount // 2, amount - 1000], [70, 15, 10, 5])[0]
        # Some dates typed as text, day first, the way they were keyed in.
        when_cell = when.strftime("%d/%m/%Y") if i % 9 == 4 and when.day > 12 else when
        visits.append(
            [
                f"V-26{i + 1:03d}",
                when_cell,
                patient[0],
                service[0],
                doctor,
                qty,
                f"=VLOOKUP(D{r},Services!$A$2:$D${len(SERVICES) + 1},4,FALSE)",
                f"=F{r}*G{r}",
                paid,
                f'=IF(K{r}="Cancelled",0,MAX(0,H{r}-I{r}))',
                status,
                f'=IF(K{r}<>"Completed","Void",IF(J{r}=0,"Paid",IF(I{r}=0,"Unpaid","Part paid")))',
            ]
        )
    return patients, visits


PATIENT_HEADERS = [
    "Patient_ID",
    "Full_Name",
    "Phone",
    "Date_of_Birth",
    "Gender",
    "HMO",
    "Registered_On",
    "Total_Visits",
    "Outstanding_NGN",
]
SERVICE_HEADERS = [
    "Service_Code",
    "Service_Name",
    "Category",
    "Fee_NGN",
    "Times_Billed",
    "Revenue_NGN",
]
DOCTOR_HEADERS = ["Doctor_Name", "Specialty", "Visits_Seen"]
VISIT_HEADERS = [
    "Visit_No",
    "Visit_Date",
    "Patient_ID",
    "Service_Code",
    "Doctor",
    "Qty",
    "Fee_NGN",
    "Amount_NGN",
    "Paid_NGN",
    "Balance_NGN",
    "Visit_Status",
    "Payment_Status",
]


def build_files():
    patients, visits = data()
    last = FIRST + VISITS - 1
    vis = lambda col: f"Visits!${col}${FIRST}:${col}${last}"  # noqa: E731
    sheets = {
        "Patients": {
            "headers": PATIENT_HEADERS,
            "text": ["Phone"],
            "rows": [
                p + [f"=COUNTIF({vis('C')},A{n})", f"=SUMIF({vis('C')},A{n},{vis('J')})"]
                for n, p in enumerate(patients, 2)
            ],
        },
        "Services": {
            "headers": SERVICE_HEADERS,
            "rows": [
                list(s)
                + [
                    f"=COUNTIF({vis('D')},A{n})",
                    f'=SUMIFS({vis("H")},{vis("D")},A{n},{vis("K")},"<>Cancelled",{vis("K")},"<>No-show")',
                ]
                for n, s in enumerate(SERVICES, 2)
            ],
        },
        "Doctors": {
            "headers": DOCTOR_HEADERS,
            "rows": [[d, s, f"=COUNTIF({vis('E')},A{n})"] for n, (d, s) in enumerate(DOCTORS, 2)],
        },
        "Visits": {
            "above": [["SUNRISE FAMILY CLINIC — VISIT LOG 2026"], []],
            "headers": VISIT_HEADERS,
            "rows": visits,
            "below": [
                [
                    "TOTAL",
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    f"=SUM(H{FIRST}:H{last})",
                    f"=SUM(I{FIRST}:I{last})",
                    f"=SUM(J{FIRST}:J{last})",
                ]
            ],
        },
    }
    return patients, visits, sheets


def worked_out(patients, visits):
    """Every formula column worked out in plain Python: what the owner means."""
    fees = {s[0]: s[3] for s in SERVICES}
    v_rows = []
    for v in visits:
        visit_no, when, pid, code, doctor, qty, _, _, paid, _, status, _ = v
        fee = fees[code]
        amount = fee * qty
        balance = 0 if status == "Cancelled" else max(0, amount - paid)
        if status != "Completed":
            pay = "Void"
        elif balance == 0:
            pay = "Paid"
        elif paid == 0:
            pay = "Unpaid"
        else:
            pay = "Part paid"
        if isinstance(when, str):
            d, m, y = (int(x) for x in when.split("/"))
            when = date(y, m, d)
        v_rows.append(
            dict(
                zip(
                    VISIT_HEADERS,
                    [
                        visit_no,
                        when,
                        pid,
                        code,
                        doctor.strip(),
                        qty,
                        fee,
                        amount,
                        paid,
                        balance,
                        status,
                        pay,
                    ],
                    strict=True,
                )
            )
        )
    p_rows = []
    for p in patients:
        mine = [v for v in v_rows if v["Patient_ID"] == p[0]]
        p_rows.append(
            dict(
                zip(
                    PATIENT_HEADERS,
                    [p[0], p[1].strip(), *p[2:], len(mine), sum(v["Balance_NGN"] for v in mine)],
                    strict=True,
                )
            )
        )
    s_rows = []
    for s in SERVICES:
        mine = [v for v in v_rows if v["Service_Code"] == s[0]]
        done = [v for v in mine if v["Visit_Status"] not in ("Cancelled", "No-show")]
        s_rows.append(
            dict(
                zip(
                    SERVICE_HEADERS,
                    list(s) + [len(mine), sum(v["Amount_NGN"] for v in done)],
                    strict=True,
                )
            )
        )
    d_rows = [
        dict(zip(DOCTOR_HEADERS, [d, sp, sum(1 for v in v_rows if v["Doctor"] == d)], strict=True))
        for d, sp in DOCTORS
    ]
    return {"Patients": p_rows, "Services": s_rows, "Doctors": d_rows, "Visits": v_rows}


def design(rows) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, rows[sheet], overrides, **kw)

    return proposal(
        "A family clinic that sees patients for consultations, lab tests and procedures and "
        "keeps a log of visits, fees and what each patient still owes.",
        [
            t(
                "Patients",
                "Patients",
                {
                    "Patient_ID": key(label="Patient ID"),
                    "Full_Name": title(label="Full name"),
                    "Phone": {"kind": "text", "unique": True},
                    "Date_of_Birth": {"label": "Date of birth"},
                    "HMO": {"kind": "enum", "options": ["AXA Mansard", "Hygeia"]},
                    "Registered_On": {"label": "Registered on"},
                    "Outstanding_NGN": {"label": "Outstanding", "kind": "money", "role": "money"},
                },
                icon="user",
            ),
            t(
                "Services",
                "Services",
                {
                    "Service_Code": key(label="Service code"),
                    "Service_Name": title(label="Service name", unique=True),
                    "Fee_NGN": {"label": "Fee", "kind": "money", "role": "money"},
                    "Revenue_NGN": {"label": "Revenue", "kind": "money", "role": "money"},
                },
                icon="stethoscope",
            ),
            t(
                "Doctors",
                "Doctors",
                {
                    "Doctor_Name": title(label="Doctor name", unique=True),
                    "Specialty": {"kind": "text"},
                },
                icon="user-round",
            ),
            t(
                "Visits",
                "Visits",
                {
                    "Visit_No": key(label="Visit no", role="title"),
                    "Visit_Date": {
                        "label": "Visit date",
                        "kind": "date",
                        "role": "date",
                        "required": True,
                    },
                    "Patient_ID": link("Patients", "Each visit is by one patient")
                    | {"label": "Patient", "required": True},
                    "Service_Code": link("Services", "Each visit is for one service")
                    | {"label": "Service", "required": True},
                    "Doctor": link("Doctors", "Each visit is with one doctor"),
                    "Qty": {"role": "quantity"},
                    "Fee_NGN": {"label": "Fee", "kind": "money", "role": "money"},
                    "Amount_NGN": {"label": "Amount", "kind": "money", "role": "money"},
                    "Paid_NGN": {"label": "Paid", "kind": "money", "role": "money"},
                    "Balance_NGN": {"label": "Balance", "kind": "money", "role": "money"},
                    "Visit_Status": {"role": "status"},
                    "Payment_Status": {"role": "status"},
                },
                icon="calendar-check",
            ),
        ],
    )


def checks(rows) -> dict:
    visits = rows["Visits"]
    services = {s["Service_Code"]: s for s in rows["Services"]}
    patients = {p["Patient_ID"]: p for p in rows["Patients"]}
    done = lambda v: v["Visit_Status"] == "Completed"  # noqa: E731
    owing = lambda v: v["Balance_NGN"] > 0  # noqa: E731
    by_name = lambda v: patients[v["Patient_ID"]]["Full_Name"]  # noqa: E731
    december = lambda v: done(v) and v["Visit_Date"].month == 12  # noqa: E731
    first = next(s for s in rows["Services"] if s["Service_Code"] == "SV-02")
    p3 = patients["P-0003"]
    return {
        "totals": [
            {"table": "Visits", "field": "Amount", "value": total(visits, "Amount_NGN")},
            {"table": "Visits", "field": "Paid", "value": total(visits, "Paid_NGN")},
            {"table": "Visits", "field": "Balance", "value": total(visits, "Balance_NGN")},
            {
                "table": "Patients",
                "field": "Outstanding",
                "value": total(rows["Patients"], "Outstanding_NGN"),
            },
        ],
        "ask": [
            {
                "q": "Which patients owe me the most?",
                "query": {
                    "table": "Visits",
                    "where": {"all": [{"field": "Balance", "op": "gt", "value": 0}]},
                    "group_by": [{"field": "Patient"}],
                    "measures": [{"agg": "sum", "field": "Balance"}],
                    "order_by": [{"by": "m0", "dir": "desc"}],
                    "limit": 3,
                },
                # The patient link shows the patient's title: their name.
                "answer": grouped(visits, by_name, "Balance_NGN", owing, top=3),
                "ordered": True,
            },
            {
                "q": "How much did each kind of service bring in?",
                "query": {
                    "table": "Visits",
                    "where": {"all": [{"field": "Visit status", "op": "eq", "value": "Completed"}]},
                    "group_by": [{"field": "Category", "via": ["Service"]}],
                    "measures": [{"agg": "sum", "field": "Amount"}],
                },
                "answer": grouped(
                    visits, lambda v: services[v["Service_Code"]]["Category"], "Amount_NGN", done
                ),
            },
            {
                "q": "How many visits did each doctor see?",
                "query": {
                    "table": "Visits",
                    "group_by": [{"field": "Doctor"}],
                    "measures": [{"agg": "count"}],
                },
                "answer": grouped(visits, "Doctor", None, agg="count"),
            },
            {
                "q": "How much did I bill this month?",
                "query": {
                    "table": "Visits",
                    "where": {
                        "all": [
                            {"field": "Visit status", "op": "eq", "value": "Completed"},
                            {"field": "Visit date", "op": "in_period", "value": "this_month"},
                        ]
                    },
                    "measures": [{"agg": "sum", "field": "Amount"}, {"agg": "count"}],
                },
                "answer": [
                    [total(visits, "Amount_NGN", december), sum(1 for v in visits if december(v))]
                ],
            },
            {
                "q": "How many visits are unpaid or part paid?",
                "query": {
                    "table": "Visits",
                    "where": {
                        "all": [
                            {
                                "field": "Payment status",
                                "op": "in",
                                "value": ["Unpaid", "Part paid"],
                            }
                        ]
                    },
                    "group_by": [{"field": "Payment status"}],
                    "measures": [{"agg": "count"}, {"agg": "sum", "field": "Balance"}],
                },
                "answer": [
                    [
                        s,
                        sum(1 for v in visits if v["Payment_Status"] == s),
                        total(visits, "Balance_NGN", lambda v, s=s: v["Payment_Status"] == s),
                    ]
                    for s in ("Part paid", "Unpaid")
                    if any(v["Payment_Status"] == s for v in visits)
                ],
            },
        ],
        "reports": {
            "who_owes_you": {
                "table": "Visits",
                # Ties in the amount owed: matched as a set (the order among equals is free).
                "rows": grouped(visits, by_name, "Balance_NGN", owing),
            },
        },
        "new_records": [
            {
                "table": "Visits",
                "values": {
                    "Visit no": "V-26901",
                    "Visit date": TODAY.isoformat(),
                    "Patient": "P-0003",
                    "Service": first["Service_Name"],
                    "Doctor": "Dr. Emeka Obi",
                    "Qty": 1,
                    "Paid": "10000",
                    "Visit status": "Completed",
                },
                "expect": {
                    "Fee": money(first["Fee_NGN"]),
                    "Amount": money(first["Fee_NGN"]),
                    "Balance": money(first["Fee_NGN"] - 10000),
                    "Payment status": "Part paid",
                },
                "effects": [
                    {
                        "table": "Patients",
                        "key": "Patient ID",
                        "record": "P-0003",
                        "field": "Total visits",
                        "value": p3["Total_Visits"] + 1,
                    },
                    {
                        "table": "Patients",
                        "key": "Patient ID",
                        "record": "P-0003",
                        "field": "Outstanding",
                        "value": money(Decimal(p3["Outstanding_NGN"]) + first["Fee_NGN"] - 10000),
                    },
                    {
                        "table": "Services",
                        "key": "Service code",
                        "record": "SV-02",
                        "field": "Times billed",
                        "value": first["Times_Billed"] + 1,
                    },
                    {
                        "table": "Services",
                        "key": "Service code",
                        "record": "SV-02",
                        "field": "Revenue",
                        "value": money(Decimal(first["Revenue_NGN"]) + first["Fee_NGN"]),
                    },
                ],
            }
        ],
    }


def main() -> None:
    case_dir = CASES / SLUG
    patients, visits, sheets = build_files()
    draft = write_workbook(case_dir / "build" / FILE, sheets)
    saved = recalculate(draft)  # Excel-like: formulas with their saved results
    (case_dir / "files").mkdir(parents=True, exist_ok=True)
    shutil.copy(saved, case_dir / "files" / FILE)
    shutil.rmtree(case_dir / "build")
    rows = worked_out(patients, visits)
    values = case_dir / "files" / FILE
    for sheet, header_row in (("Patients", 1), ("Services", 1), ("Doctors", 1), ("Visits", 3)):
        same_as_spreadsheet(
            rows[sheet], sheet_rows_at(values, sheet, header_row, len(rows[sheet])), sheet
        )
    write_case(
        case_dir,
        title="Sunrise Family Clinic (saved results, title and totals rows, phone numbers)",
        business={
            "name": "Sunrise Family Clinic",
            "business_type": "services",
            "description": "A small family clinic in Surulere. Patients come for consultations, "
            "lab tests, antenatal care and small procedures. We bill per visit and many "
            "patients pay part now and the rest later, so we track what each one owes.",
            "quick_facts": ["Patients pay in parts"],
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
