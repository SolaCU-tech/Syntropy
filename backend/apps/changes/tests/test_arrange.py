"""Arrangement suggestions: text -> choices, text -> link, notes -> fields (with undo)."""

import pytest

from apps.ai.models import AIUsage
from apps.ai.providers import FakeProvider, override_provider
from apps.changes import arrange, engine
from apps.reports.models import Report
from apps.storage.models import BusinessRecord, RecordRelationship
from apps.storage.store import get_record_store
from apps.storage.testing import CUSTOMERS, retail_with_policies

pytestmark = pytest.mark.django_db

NAME, AREA, REP = "fld_customer_name", "fld_customer_area", "fld_customer_rep"
NOTES = "fld_customer_notes"
STAFF, STAFF_NAME = "tbl_staff", "fld_staff_name"


@pytest.fixture
def published_ssd():
    doc = retail_with_policies()
    customers = next(t for t in doc["tables"] if t["id"] == CUSTOMERS)
    customers["fields"] += [
        {"id": REP, "key": "sales_rep", "label": "Sales rep", "type": "text"},
        {"id": NOTES, "key": "notes", "label": "Notes", "type": "text"},
    ]
    doc["tables"].append(
        {
            "id": STAFF,
            "key": "staff",
            "label": "Staff",
            "fields": [
                {
                    "id": STAFF_NAME,
                    "key": "name",
                    "label": "Name",
                    "type": "text",
                    "required": True,
                    "display_role": "title",
                }
            ],
        }
    )
    return doc


REPS = ["Bola", "chidi", "Bola", "Chidi", "Bola", "Dayo"]
AREAS = ["Yaba"] * 10 + ["Ikeja"] * 6 + ["ikeja "] * 2 + ["Lekki"] * 7


@pytest.fixture
def people(store, owner):
    for name in ("Bola", "Chidi"):
        store.create(STAFF, {STAFF_NAME: name}, actor=owner)
    made = []
    for i, area in enumerate(AREAS):
        rep = REPS[i % 6] if i < 24 else None
        size = 38 + i % 5
        notes = f"Size: {size}, prefers delivery to the office" if i % 2 else "Walk-in buyer"
        values = {NAME: f"Customer {i}", AREA: area, NOTES: notes}
        if rep:
            values[REP] = rep
        made.append(store.create(CUSTOMERS, values, actor=owner))
    return made


def idea(ideas, op):
    return next(i for i in ideas if i["operations"][0]["op"] == op)


def field(workspace, table, field_id):
    schema = get_record_store(workspace).schema
    return next(f for f in schema.ssd.table_by_id(table).fields if f.id == field_id)


def test_a_short_list_of_text_becomes_choices_and_back(store, owner, workspace, people):
    report = Report.objects.create(
        workspace=workspace,
        title="Ikeja customers",
        query={
            "table": CUSTOMERS,
            "where": {"all": [{"field": AREA, "op": "eq", "value": "Ikeja"}]},
            "measures": [{"agg": "count"}],
        },
    )
    choice = idea(arrange.ideas(workspace), "convert_to_choice")
    assert choice["operations"][0]["field"] == AREA
    labels = [o["label"] for o in choice["operations"][0]["options"]]
    assert labels == ["Yaba", "Ikeja", "Lekki"]  # "ikeja " is the same choice

    proposal = engine.propose(workspace, **choice)
    assert any("list of choices" in line for line in proposal.impact["lines"])
    assert proposal.impact["records"]["changed"] == len(AREAS)
    assert any(e["before"] == "ikeja " for e in proposal.impact["examples"])
    engine.approve(proposal, owner)

    assert field(workspace, CUSTOMERS, AREA).type == "enum"
    values = {str(r.id): r.data[AREA] for r in BusinessRecord.objects.filter(table_id=CUSTOMERS)}
    keys = {o["label"]: o["key"] for o in choice["operations"][0]["options"]}
    assert set(values.values()) == set(keys.values())
    report.refresh_from_db()
    assert report.query["where"]["all"][0]["value"] == keys["Ikeja"]

    proposal.refresh_from_db()
    engine.undo(proposal, owner)
    assert field(workspace, CUSTOMERS, AREA).type == "text"
    after = sorted(r.data[AREA] for r in BusinessRecord.objects.filter(table_id=CUSTOMERS))
    assert after == sorted(AREAS)  # the original spellings come back
    report.refresh_from_db()
    assert report.query["where"]["all"][0]["value"] == "Ikeja"


def test_names_of_another_tables_records_become_a_link_and_back(store, owner, workspace, people):
    link = idea(arrange.ideas(workspace), "convert_to_link")
    op = link["operations"][0]
    assert (op["field"], op["to_table"]) == (REP, STAFF)
    assert [n["name"] for n in op["create"]] == ["Dayo"]  # not a staff member yet

    proposal = engine.propose(workspace, **link)
    assert any("Adds 1 Staff records" in line for line in proposal.impact["lines"])
    engine.approve(proposal, owner)
    assert field(workspace, CUSTOMERS, REP).type == "reference"
    assert BusinessRecord.objects.filter(table_id=STAFF).count() == 3
    rel = proposal.operations[0]["relationship_id"]
    assert RecordRelationship.objects.filter(relationship_id=rel).count() == 24
    assert not BusinessRecord.objects.filter(table_id=CUSTOMERS, data__has_key=REP).exists()

    proposal.refresh_from_db()
    engine.undo(proposal, owner)
    assert field(workspace, CUSTOMERS, REP).type == "text"
    reps = sorted(
        r.data[REP] for r in BusinessRecord.objects.filter(table_id=CUSTOMERS, data__has_key=REP)
    )
    assert reps == sorted(REPS * 4)
    assert BusinessRecord.objects.filter(table_id=STAFF).count() == 2  # Dayo taken away again
    assert not RecordRelationship.objects.filter(relationship_id=rel).exists()


def test_labelled_notes_become_a_field(store, owner, workspace, people):
    notes = idea(arrange.ideas(workspace), "add_field")
    op = notes["operations"][0]
    assert {k: op["field"][k] for k in ("label", "type")} == {"label": "Size", "type": "decimal"}
    assert len(op["fill"]) == 12 and set(op["fill"].values()) <= {"38", "39", "40", "41", "42"}
    proposal = engine.propose(workspace, **notes)
    engine.approve(proposal, owner)
    assert any(f.label == "Size" for f in get_record_store(workspace).schema.ssd.tables[0].fields)


def test_suggestions_are_made_once(store, owner, workspace, people):
    first = arrange.suggest(workspace)
    assert {p.source for p in first} == {"detector:choices", "detector:link", "detector:notes"}
    assert arrange.suggest(workspace) == []


def test_ai_ideas_are_checked_against_the_records(store, owner, workspace, people, settings):
    settings.ARRANGE_AI = True
    answer = {
        "ideas": [
            {
                "table": "Customers",
                "notes_field": "Notes",
                "phrase": "delivery",
                "field_label": "Office delivery",
                "kind": "yes_no",
                "why": "Many customers ask for office delivery.",
            },
            {
                "table": "Customers",
                "notes_field": "Notes",
                "phrase": "gift wrap",  # never written: dropped
                "field_label": "Gift wrap",
                "kind": "yes_no",
                "why": "Made up.",
            },
            {
                "table": "Customers",
                "notes_field": "Notes",
                "phrase": "walk in buyer",
                "field_label": "Name",  # the table has it already: dropped
                "kind": "yes_no",
                "why": "Clash.",
            },
        ]
    }
    provider = FakeProvider({"arrange": answer})
    with override_provider(provider):
        made = [p for p in arrange.suggest(workspace, ai=True) if p.source == "ai:notes"]
        again = arrange.ai_ideas(workspace, [])  # ran this week already
    assert len(made) == 1
    op = made[0].operations[0]
    assert (op["field"]["label"], op["field"]["type"]) == ("Office delivery", "boolean")
    assert len(op["fill"]) == 12
    sent = provider.requests[0].prompt
    assert "Customer 1" not in sent and "prefers delivery to the office" not in sent
    assert again == []
    assert AIUsage.objects.filter(workspace=workspace, purpose="arrange").count() == 1


def test_counts_written_in_words_become_number_fields(store, owner, workspace):
    texts = ["1 ripe 1 unripe", "5 ripe 5 unripe", "2 ripe, 1 unripe", "3 ripe"]
    texts += ["all ripe"] * 6 + ["2 ripe 2 ripe", "jar. 6800"]
    made = [
        store.create(CUSTOMERS, {NAME: f"Customer {i}", NOTES: text}, actor=owner)
        for i, text in enumerate(texts)
    ]
    counts = next(i for i in arrange.ideas(workspace) if i["source"] == "detector:counts")
    ripe, unripe = counts["operations"]
    assert (ripe["field"], unripe["field"]) == (
        {"label": "Ripe", "type": "integer"},
        {"label": "Unripe", "type": "integer"},
    )
    ids = [str(r.id) for r in made]
    # Only values that are counts and nothing else; a word written twice isn't guessed at.
    assert ripe["fill"] == {ids[0]: 1, ids[1]: 5, ids[2]: 2, ids[3]: 3}
    assert unripe["fill"] == {ids[0]: 1, ids[1]: 5, ids[2]: 1}
    proposal = engine.propose(workspace, **counts)
    engine.approve(proposal, owner)
    labels = {f.label for f in get_record_store(workspace).schema.ssd.table_by_id(CUSTOMERS).fields}
    assert {"Ripe", "Unripe", "Notes"} <= labels


def test_a_value_naming_one_kind_is_the_records_whole_quantity(store, workspace, make_sale):
    """ "all ripe" on a quantity of 4 is 4 ripe and 0 unripe; other text is left empty."""
    texts = ["1 ripe 1 unripe"] * 3 + ["all ripe", "ripe"] + ["jar. 6800"] * 7
    made = [
        make_sale(fld_sale_quantity=2 if i < 3 else 4, fld_sale_notes=t)
        for i, t in enumerate(texts)
    ]
    idea = next(i for i in arrange.ideas(workspace) if i["source"] == "detector:counts")
    ripe, unripe = (op["fill"] for op in idea["operations"])
    ids = [str(r.id) for r in made[:5]]
    assert ripe == dict(zip(ids, [1, 1, 1, 4, 4], strict=True))
    assert unripe == dict(zip(ids, [1, 1, 1, 0, 0], strict=True))
