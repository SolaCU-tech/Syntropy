"""Bright Stars College: classes, students and school-fee payments over two terms.

Saved with formula results. Admission numbers with slashes (SMS/2024/017), two students
with the same name in different classes, guardian phones with a leading 0 and spaces,
receipt numbers that are plain numbers, choices typed in different cases, and totals that
count only confirmed payments for the current term.

python -m apps.golden.build.school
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

SLUG = "school"
FILE = "BrightStars_Fees_2026.xlsx"
TODAY = date(2026, 12, 10)
TERM = "1st Term 2026/27"
OLD_TERM = "3rd Term 2025/26"

CLASSES = [
    ("JSS1 Gold", "Mrs. Adaobi Nnaji", 185000),
    ("JSS1 Blue", "Mr. Kunle Ajayi", 185000),
    ("JSS2", "Mrs. Fatima Garba", 195000),
    ("JSS3", "Mr. Segun Oyelaran", 205000),
    ("SS1 Science", "Dr. Ikenna Obi", 230000),
    ("SS1 Arts", "Mrs. Yewande Coker", 220000),
    ("SS2", "Mr. Babajide Lawal", 240000),
    ("SS3", "Mrs. Rukayat Bello", 255000),
]
FIRST = [
    "Amaka",
    "Chinedu",
    "Damilola",
    "Emeka",
    "Fatima",
    "Gbemisola",
    "Ibrahim",
    "Jumoke",
    "Kelechi",
    "Lola",
    "Mariam",
    "Nnamdi",
    "Ope",
    "Rasheed",
    "Temi",
    "Uchenna",
    "Yusuf",
    "Zara",
]
LAST = [
    "Okafor",
    "Adeyemi",
    "Bello",
    "Eze",
    "Nwankwo",
    "Ogunbiyi",
    "Abubakar",
    "Coker",
    "Ilori",
    "Mensah",
]
METHODS = ["Bank transfer", "POS", "Cash", "bank transfer", "pos"]  # typed as people type
CANONICAL = {"bank transfer": "Bank transfer", "pos": "POS", "cash": "Cash"}


def data():
    rng = random.Random(4_2026)
    students = []
    for i in range(1, 49):
        cls = CLASSES[(i - 1) % len(CLASSES)][0]
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        while any(s[1] == name for s in students):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        if i == 30:
            name = students[3][1]  # the same name as student 4, in another class
        phone = "080" + "".join(str(rng.randint(0, 9)) for _ in range(8))
        if i % 5 == 0:
            phone = f"{phone[:4]} {phone[4:7]} {phone[7:]}"
        students.append(
            [
                f"SMS/2024/{i:03d}",
                name,
                rng.choice(["Female", "Male"]),
                cls,
                f"{rng.choice(['Mr.', 'Mrs.', 'Alhaji', 'Chief'])} {name.split()[1]}",
                phone,
                date(2024, 9, 9) + timedelta(days=rng.randint(0, 400)),
            ]
        )
    fees = {c: f for c, _, f in CLASSES}
    payments = []
    receipt = 4100
    for s in students:
        fee = fees[s[3]]
        # Last term's arrears, paid in July (not part of this term's totals).
        if rng.random() < 0.25:
            receipt += 1
            payments.append(
                [
                    receipt,
                    s[0],
                    date(2026, 7, rng.randint(1, 28)),
                    rng.choice([15000, 25000, 40000]),
                    rng.choice(METHODS),
                    OLD_TERM,
                    "Confirmed",
                ]
            )
        plan = rng.choices(["full", "two", "part", "none"], [45, 25, 20, 10])[0]
        parts = {
            "full": [fee],
            "two": [fee // 2, fee - fee // 2],
            "part": [rng.randrange(30, 150) * 1000 + rng.choice([0, 500])],
            "none": [],
        }[plan]
        for amount in parts:
            receipt += 1
            status = rng.choices(["Confirmed", "Pending", "Reversed"], [88, 8, 4])[0]
            payments.append(
                [
                    receipt,
                    s[0],
                    date(2026, 9, 1) + timedelta(days=rng.randint(0, 95)),
                    amount,
                    rng.choice(METHODS),
                    TERM,
                    status,
                ]
            )
    payments.sort(key=lambda p: p[2])
    return students, payments


CLASS_HEADERS = [
    "Class",
    "Form_Teacher",
    "Term_Fee_NGN",
    "Students_Enrolled",
    "Fees_Expected_NGN",
    "Fees_Collected_NGN",
]
STUDENT_HEADERS = [
    "Admission_No",
    "Student_Name",
    "Gender",
    "Class",
    "Guardian_Name",
    "Guardian_Phone",
    "Date_Admitted",
    "Term_Fee_NGN",
    "Paid_This_Term_NGN",
    "Balance_NGN",
    "Fee_Status",
]
PAYMENT_HEADERS = [
    "Receipt_No",
    "Admission_No",
    "Payment_Date",
    "Amount_NGN",
    "Method",
    "Term",
    "Status",
]


def build_sheets(students, payments):
    n_s, n_p, n_c = len(students) + 1, len(payments) + 1, len(CLASSES) + 1
    pay = lambda col: f"Payments!${col}$2:${col}${n_p}"  # noqa: E731
    stu = lambda col: f"Students!${col}$2:${col}${n_s}"  # noqa: E731
    return {
        "Classes": {
            "headers": CLASS_HEADERS,
            "rows": [
                [
                    c,
                    t,
                    f,
                    f"=COUNTIF({stu('D')},A{r})",
                    f"=C{r}*D{r}",
                    f"=SUMIF({stu('D')},A{r},{stu('I')})",
                ]
                for r, (c, t, f) in enumerate(CLASSES, 2)
            ],
        },
        "Students": {
            "headers": STUDENT_HEADERS,
            "text": ["Guardian_Phone"],
            "rows": [
                s
                + [
                    f"=VLOOKUP(D{r},Classes!$A$2:$C${n_c},3,0)",
                    f'=SUMIFS({pay("D")},{pay("B")},A{r},{pay("F")},"{TERM}",{pay("G")},"Confirmed")',
                    f"=H{r}-I{r}",
                    f'=IF(J{r}<=0,"Cleared","Owing")',
                ]
                for r, s in enumerate(students, 2)
            ],
        },
        "Payments": {"headers": PAYMENT_HEADERS, "rows": payments},
    }


def worked_out(students, payments):
    fees = {c: f for c, _, f in CLASSES}
    s_rows = []
    for s in students:
        paid = sum(p[3] for p in payments if p[1] == s[0] and p[5] == TERM and p[6] == "Confirmed")
        fee = fees[s[3]]
        balance = fee - paid
        s_rows.append(
            dict(
                zip(
                    STUDENT_HEADERS,
                    s + [fee, paid, balance, "Cleared" if balance <= 0 else "Owing"],
                    strict=True,
                )
            )
        )
    c_rows = []
    for c, t, f in CLASSES:
        mine = [s for s in s_rows if s["Class"] == c]
        c_rows.append(
            dict(
                zip(
                    CLASS_HEADERS,
                    [c, t, f, len(mine), f * len(mine), sum(s["Paid_This_Term_NGN"] for s in mine)],
                    strict=True,
                )
            )
        )
    p_rows = [dict(zip(PAYMENT_HEADERS, p, strict=True)) for p in payments]
    return {"Classes": c_rows, "Students": s_rows, "Payments": p_rows}


def design(rows) -> dict:
    def t(label, sheet, overrides, **kw):
        return draft_table(label, FILE, sheet, rows[sheet], overrides, **kw)

    return proposal(
        "A secondary school that bills a fee per class each term and records each fee "
        "payment, to see which students have cleared their fees and which still owe.",
        [
            t(
                "Classes",
                "Classes",
                {
                    "Class": title(label="Class", unique=True),
                    "Form_Teacher": {"label": "Form teacher", "kind": "text"},
                    "Term_Fee_NGN": {"label": "Term fee"},
                    "Fees_Expected_NGN": {"label": "Fees expected"},
                    "Fees_Collected_NGN": {"label": "Fees collected"},
                },
                icon="school",
            ),
            t(
                "Students",
                "Students",
                {
                    "Admission_No": key(label="Admission no"),
                    "Student_Name": title(label="Student name"),
                    "Class": link("Classes", "Each student is in one class") | {"required": True},
                    "Guardian_Name": {"label": "Guardian name", "kind": "text"},
                    "Guardian_Phone": {"label": "Guardian phone", "kind": "text"},
                    "Date_Admitted": {"label": "Date admitted"},
                    "Term_Fee_NGN": {"label": "Term fee"},
                    "Paid_This_Term_NGN": {
                        "label": "Paid this term",
                        "kind": "money",
                        "role": "money",
                    },
                    "Balance_NGN": {"label": "Balance", "kind": "money", "role": "money"},
                    "Fee_Status": {"label": "Fee status", "role": "status"},
                },
                icon="graduation-cap",
            ),
            t(
                "Payments",
                "Payments",
                {
                    # Receipt numbers are plain numbers in the file, but they name a receipt.
                    "Receipt_No": key(label="Receipt no", role="title"),
                    "Admission_No": link("Students", "Each payment is for one student")
                    | {"label": "Student", "required": True},
                    "Payment_Date": {"label": "Payment date", "required": True},
                    "Amount_NGN": {"label": "Amount", "required": True},
                    "Method": {"kind": "enum", "options": ["Bank transfer", "POS", "Cash"]},
                    "Term": {"kind": "enum", "options": [TERM, OLD_TERM]},
                    "Status": {"role": "status"},
                },
                icon="banknote",
            ),
        ],
    )


def checks(rows) -> dict:
    students = rows["Students"]
    payments = rows["Payments"]
    by_adm = {s["Admission_No"]: s for s in students}
    this_term = lambda p: p["Term"] == TERM and p["Status"] == "Confirmed"  # noqa: E731
    owing = [s for s in students if s["Balance_NGN"] > 0]
    target = min(owing, key=lambda s: (s["Balance_NGN"], s["Admission_No"]))
    cls = next(c for c in rows["Classes"] if c["Class"] == target["Class"])
    return {
        # Receipt numbers stay text: 4101, not 4,101.00 (they name a receipt).
        "totals": [
            {"table": "Payments", "field": "Amount", "value": total(payments, "Amount_NGN")},
            {
                "table": "Students",
                "field": "Paid this term",
                "value": total(students, "Paid_This_Term_NGN"),
            },
            {"table": "Students", "field": "Balance", "value": total(students, "Balance_NGN")},
            {
                "table": "Classes",
                "field": "Fees collected",
                "value": total(rows["Classes"], "Fees_Collected_NGN"),
            },
        ],
        "ask": [
            {
                "q": "How many students still owe fees, and how much in all?",
                "query": {
                    "table": "Students",
                    "where": {"all": [{"field": "Fee status", "op": "eq", "value": "Owing"}]},
                    "measures": [{"agg": "count"}, {"agg": "sum", "field": "Balance"}],
                },
                "answer": [[len(owing), money(sum(s["Balance_NGN"] for s in owing))]],
            },
            {
                "q": "How much has each class paid this term?",
                "query": {
                    "table": "Payments",
                    "where": {
                        "all": [
                            {"field": "Term", "op": "eq", "value": TERM},
                            {"field": "Status", "op": "eq", "value": "Confirmed"},
                        ]
                    },
                    "group_by": [{"field": "Class", "via": ["Student"]}],
                    "measures": [{"agg": "sum", "field": "Amount"}],
                },
                "answer": grouped(
                    payments, lambda p: by_adm[p["Admission_No"]]["Class"], "Amount_NGN", this_term
                ),
            },
            {
                "q": "How much came in by each payment method?",
                "query": {
                    "table": "Payments",
                    "where": {"all": [{"field": "Status", "op": "eq", "value": "Confirmed"}]},
                    "group_by": [{"field": "Method"}],
                    "measures": [{"agg": "sum", "field": "Amount"}],
                },
                # "bank transfer" and "Bank transfer" are one choice.
                "answer": grouped(
                    payments,
                    lambda p: CANONICAL[p["Method"].casefold()],
                    "Amount_NGN",
                    lambda p: p["Status"] == "Confirmed",
                ),
            },
            {
                "q": "Which 4 students owe the most?",
                "query": {
                    "table": "Students",
                    "select": [
                        {"field": "Student name"},
                        {"field": "Admission no"},
                        {"field": "Balance"},
                    ],
                    "order_by": [{"by": "s2", "dir": "desc"}],
                    "limit": 4,
                },
                "answer": [
                    [s["Student_Name"], s["Admission_No"], money(s["Balance_NGN"])]
                    for s in sorted(students, key=lambda s: -s["Balance_NGN"])[:4]
                ],
                "ordered": False,
            },
        ],
        "new_records": [
            {
                "table": "Payments",
                "values": {
                    "Receipt no": "9001",
                    "Student": target["Admission_No"],
                    "Payment date": TODAY.isoformat(),
                    "Amount": str(target["Balance_NGN"]),
                    "Method": "Cash",
                    "Term": TERM,
                    "Status": "Confirmed",
                },
                "expect": {},
                "effects": [
                    {
                        "table": "Students",
                        "key": "Admission no",
                        "record": target["Admission_No"],
                        "field": "Balance",
                        "value": "0",
                    },
                    {
                        "table": "Students",
                        "key": "Admission no",
                        "record": target["Admission_No"],
                        "field": "Fee status",
                        "value": "Cleared",
                    },
                    {
                        "table": "Classes",
                        "key": "Class",
                        "record": cls["Class"],
                        "field": "Fees collected",
                        "value": money(Decimal(cls["Fees_Collected_NGN"]) + target["Balance_NGN"]),
                    },
                ],
            }
        ],
    }


def main() -> None:
    case_dir = CASES / SLUG
    students, payments = data()
    draft = write_workbook(case_dir / "build" / FILE, build_sheets(students, payments))
    saved = recalculate(draft)
    (case_dir / "files").mkdir(parents=True, exist_ok=True)
    shutil.copy(saved, case_dir / "files" / FILE)
    shutil.rmtree(case_dir / "build")
    rows = worked_out(students, payments)
    values = case_dir / "files" / FILE
    for sheet in ("Classes", "Students", "Payments"):
        same_as_spreadsheet(rows[sheet], sheet_rows_at(values, sheet, 1, len(rows[sheet])), sheet)
    write_case(
        case_dir,
        title="Bright Stars College fees (saved results, slashed IDs, numeric receipt numbers)",
        business={
            "name": "Bright Stars College",
            "business_type": "services",
            "description": "A private secondary school in Ibadan. Each class has a fee per term "
            "and parents pay in full or in parts by transfer, POS or cash. I need to know who "
            "has cleared their fees and who still owes.",
            "quick_facts": ["Parents pay in parts"],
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
