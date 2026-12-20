"""Read-only checks on the whole file, for the design AI and the QA AI (ADR-34)."""

import copy

from apps.ai.investigate import CheckRequest, Investigator
from apps.ai.providers import FakeProvider, override_provider
from apps.ingestion.parsing import read_csv
from apps.ingestion.pipeline import _source_sheet
from apps.ingestion.profiling import split_sheets


def _sheet(name, text):
    sheet = split_sheets([read_csv(text.encode(), name=name)])[0]
    return _source_sheet(f"{name}.csv", sheet)


CLIENTS = _sheet(
    "Clients",
    "Client,Branch,Lifetime spend,Tier\n"
    "Dangote,Apapa,900000,Gold\n"
    "Dangote,Ikeja,900000,Gold\n"
    "Zenith,VI,170000,Bronze\n"
    "Zenith,Lekki,170000,Silver\n"
    "Olam,Ikeja,50000,Silver\n",
)
WAYBILLS = _sheet(
    "Waybills",
    "Waybill,Client,Amount,Paid,Balance,Status\n"
    "WB-1,Dangote,400000,100000,300000,Delivered\n"
    "WB-2,Zenith,120000,120000,0,Delivered\n"
    "WB-3,Dangote,500000,0,500000,In transit\n"
    "WB-4,Olam,50000,0,0,Cancelled\n"
    "WB-5,Zenith,50000,0,0,Cancelled\n"
    "WB-6,Unilever,70000,20000,50000,In transit\n",
)


def run(**kw):
    return Investigator([CLIENTS, WAYBILLS]).run([CheckRequest(id="c1", **kw)])[0]["answer"]


def test_values_and_unique():
    answer = run(check="values", sheet="Waybills", column="Status")
    assert answer["values"] == [["Delivered", 2], ["In transit", 2], ["Cancelled", 2]]
    answer = run(check="unique", sheet="Clients", column="Client")
    assert answer["unique"] is False and answer["repeated_values"] == 2
    assert answer["examples"][0] == {"value": "Dangote", "rows": [2, 3]}


def test_same_within_finds_company_totals_on_branch_rows():
    answer = run(
        check="same_within", sheet="Clients", name_column="Client", column="Lifetime spend"
    )
    assert answer["one_value_per_name"] is True and answer["names_on_several_rows"] == 2
    answer = run(check="same_within", sheet="Clients", name_column="Client", column="Tier")
    assert answer["one_value_per_name"] is False
    assert answer["examples"][0]["name"] == "Zenith"


def test_match_and_compare_total():
    answer = run(
        check="match",
        sheet="Waybills",
        column="Client",
        other_sheet="Clients",
        other_column="Client",
    )
    assert answer == {"values": 4, "found": 3, "not_found": ["Unilever"], "not_found_count": 1}
    answer = run(
        check="compare_total",
        sheet="Clients",
        key_column="Client",
        column="Lifetime spend",
        other_sheet="Waybills",
        other_key_column="Client",
        other_column="Amount",
        agg="sum",
    )
    # Dangote 900,000 on both branch rows; Zenith's 170,000 counts its cancelled waybill.
    assert answer["agree"] == 5 and answer["rows_compared"] == 5
    answer = run(
        check="compare_total",
        sheet="Clients",
        key_column="Client",
        column="Lifetime spend",
        other_sheet="Waybills",
        other_key_column="Client",
        other_column="Amount",
        agg="sum",
        where_column="Status",
        op="ne",
        value="Cancelled",
    )
    assert answer["differ"] == 3  # Zenith twice (120,000) and Olam (0)


def test_rows_where_and_rows_share():
    answer = run(check="rows_where", sheet="Waybills", where_column="Balance", op="eq", value="0")
    assert answer["rows"] == 3 and [r["row"] for r in answer["examples"]] == [3, 5, 6]
    answer = run(check="rows_share", sheet="Waybills", rows=[5, 6])
    assert {"column": "Status", "value": "Cancelled"} in answer["only_these_rows_have"]


def test_try_rule_names_the_rows_and_what_they_share():
    answer = run(check="try_rule", sheet="Waybills", column="Balance", formula="=[Amount]-[Paid]")
    assert answer["disagree_rows"] == [5, 6] and answer["agree"] == 4
    assert answer["examples"][0] == {"row": 5, "file": "0", "formula_gives": "50000"}
    assert answer["all_disagreeing_rows_have"][0]["value"] == "Cancelled"


def test_a_wrong_name_is_an_error_not_a_guess():
    answer = run(check="values", sheet="Nope", column="Status")
    assert "no sheet 'Nope'" in answer["error"]
    answer = run(check="values", sheet="Waybills", column="Colour")
    assert "no column 'Colour'" in answer["error"] and "Status" in answer["error"]


# --- In the pipeline ---------------------------------------------------------------------


def _gold():
    from apps.ai.evaluation.runner import load_cases

    return load_cases(["01"])[0]


def _design(responder, settings, rounds=2):
    from apps.ai.client import UsageSink
    from apps.ingestion.parsing import read_file
    from apps.ingestion.pipeline import BusinessInput, SourceInput, propose_and_check

    settings.AI_INVESTIGATION_ROUNDS = rounds
    case = _gold()
    from apps.ai.evaluation.runner import case_files

    sources = [
        SourceInput(file=name, sheets=split_sheets(read_file(name, data)))
        for name, data in case_files(case).items()
    ]
    business = BusinessInput(
        name="Shop",
        business_type="retail_shop",
        description="A shop.",
        quick_facts=[],
        currency="NGN",
    )
    provider = FakeProvider(responder)
    with override_provider(provider):
        design = propose_and_check(business, sources, UsageSink())
    return design, provider


def test_the_designer_checks_then_designs_citing_the_answers(settings):
    rounds = iter(
        [
            {
                "checks": [
                    {"id": "c1", "check": "unique", "sheet": "sales_jan", "column": "Customer"}
                ]
            },
            {
                "checks": [
                    {"id": "c2", "check": "values", "sheet": "sales_jan", "column": "Payment"}
                ]
            },
            {"checks": [{"id": "c3", "check": "values", "sheet": "sales_jan", "column": "Qty"}]},
        ]
    )
    design, provider = _design(
        {"investigate": lambda: next(rounds), "proposal": copy.deepcopy(_gold()["gold_proposal"])},
        settings,
    )
    purposes = [r.purpose for r in provider.requests]
    assert purposes == ["investigate", "investigate", "proposal", "qa_investigate", "qa"]
    # Round 2 sees round 1's answers; the design sees both rounds.
    assert '"repeated_values"' in provider.requests[1].prompt
    assert '"investigation"' in provider.requests[2].prompt
    assert '"Credit"' in provider.requests[2].prompt
    assert [r["round"] for r in design.proposal["investigation"]] == [1, 2]
    # The QA never sees the designer's checks (ADR-05).
    assert '"investigation"' not in provider.requests[3].prompt
    assert '"investigation"' not in provider.requests[4].prompt


def test_no_rounds_means_no_checks(settings):
    design, provider = _design({"proposal": copy.deepcopy(_gold()["gold_proposal"])}, settings, 0)
    assert [r.purpose for r in provider.requests] == ["proposal", "qa"]
    assert "investigation" not in design.proposal


def test_a_qa_issue_with_no_evidence_is_a_note_not_a_question(settings):
    qa = {
        "verdict": "flag",
        "confidence": 0.9,
        "summary": "Two things.",
        "issues": [
            {
                "severity": "warning",
                "table": "Customers",
                "message": "Customer names repeat (q1).",
                "confidence": 0.9,
                "evidence": ["q1"],
            },
            {"severity": "warning", "message": "Maybe a Suppliers table?", "confidence": 0.5},
        ],
    }
    design, provider = _design(
        {
            "proposal": copy.deepcopy(_gold()["gold_proposal"]),
            "qa_investigate": {
                "checks": [
                    {"id": "q1", "check": "unique", "sheet": "sales_jan", "column": "Customer"}
                ]
            },
            "qa": qa,
        },
        settings,
    )
    flags = {i.message: i for i in design.base_items if i.kind == "qa_flag"}
    backed = flags["Customer names repeat (q1)."]
    assert backed.severity == "must_decide"
    assert backed.payload["evidence"][0]["answer"]["unique"] is False
    assert flags["Maybe a Suppliers table?"].severity == "assumed"
    assert "<qa_checks>" in provider.requests[-1].prompt


def test_the_answer_schema_stays_small_for_gemini():
    """Gemini refused the first schema ("too many states"): every field is required now, with
    no optional, nullable or length-limited fields."""
    from apps.ai.investigate import CHECK_PLAN_JSON_SCHEMA

    item = CHECK_PLAN_JSON_SCHEMA["properties"]["checks"]["items"]
    assert set(item["required"]) == set(item["properties"])
    text = str(CHECK_PLAN_JSON_SCHEMA)
    assert "null" not in text and "maxItems" not in text


def test_arguments_arrive_as_name_value_strings():
    from apps.ai.investigate import CheckPlan

    plan = CheckPlan.model_validate(
        {
            "checks": [
                {
                    "id": "c1",
                    "check": "compare_total",
                    "sheet": "Clients",
                    "params": [
                        "key_column=Name",
                        "column=Total",
                        "other_sheet=Sales",
                        "other_key_column = Client",
                        "other_column=Amount",
                        "agg=SUM",
                        "op=ne",
                        "value=Cancelled",
                        "nonsense=1",
                        "column_without_value",
                    ],
                    "why": "is the total worked out?",
                },
                {"id": "c2", "check": "rows_share", "sheet": "Sales", "params": ["rows=4, 9,12"]},
                *[
                    {"id": f"x{n}", "check": "values", "sheet": "S", "params": []}
                    for n in range(20)
                ],
            ],
            "done": False,
        }
    )
    first = plan.checks[0]
    assert (first.key_column, first.column, first.other_key_column) == ("Name", "Total", "Client")
    assert (first.agg, first.op, first.value) == ("sum", "ne", "Cancelled")
    assert plan.checks[1].rows == [4, 9, 12]
    assert len(plan.checks) == 15
