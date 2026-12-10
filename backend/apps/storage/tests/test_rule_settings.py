"""Changing how a value is worked out after the workspace is live (ADR-32)."""

import pytest

from apps.storage.tests.test_worked_out import (
    CUSTOMERS,
    SALES,
    SPEND,
    TOTAL,
    sale,
    worked_out_doc,
)
from apps.tenancy.models import Membership, Role

BALANCE = "fld_sale_amount_paid"


@pytest.fixture
def published_ssd():
    return worked_out_doc()


@pytest.fixture
def product(make_product):
    return make_product(fld_product_unit_price="500.00", fld_product_wholesale_price="450.00")


@pytest.fixture
def api(client, owner, workspace):
    client.force_login(owner)
    base = f"/api/workspaces/{workspace.id}/tables/"

    def call(method, path, body=None):
        return getattr(client, method)(base + path, body, content_type="application/json")

    return call


def test_the_settings_list_each_rule_in_plain_words(api, store):
    data = api("get", f"{SALES}/rules/").json()
    total = next(f for f in data["fields"] if f["id"] == TOTAL)
    assert total["words"] == "Quantity × Unit price" and total["live"]
    product = next(link for link in data["links"] if link["field"] == "Product")
    assert product["table"] == "Products" and "Wholesale price" in product["fields"]


def test_a_rule_is_previewed_then_saved(api, store, owner, product):
    s = sale(store, owner, product, quantity=2)
    url = f"{SALES}/rules/{BALANCE}/"
    preview = api("post", url + "preview/", {"formula": "=[Total]-[Quantity]*10"})
    assert preview.status_code == 200, preview.content
    assert preview.json() == {"words": "Total − (Quantity × 10)", "kind": "formula"}
    saved = api("put", url, {"formula": "=[Total]-[Quantity]*10"})
    assert saved.status_code == 200, saved.content
    assert store.__class__(store.workspace).get(SALES, s.id).values[BALANCE] == "980.00"


def test_a_linked_field_by_name(api, store, owner, product):
    response = api(
        "post",
        f"{SALES}/rules/{BALANCE}/preview/",
        {"formula": "=[Product].[Wholesale price]*[Quantity]"},
    )
    assert response.status_code == 200, response.content
    assert response.json()["kind"] == "fill"
    assert response.json()["words"] == "Wholesale price of the product × Quantity"


def test_a_new_filled_in_rule_fills_records_that_have_no_value(api, store, owner, product):
    s = sale(store, owner, product, quantity=2)
    response = api("put", f"{SALES}/rules/fld_sale_notes/", {"formula": "=[Product].[Name]"})
    assert response.status_code == 200, response.content
    notes = store.__class__(store.workspace).get(SALES, s.id).values["fld_sale_notes"]
    assert notes == product.values["fld_product_name"]


def test_removing_a_live_rule_keeps_its_values(api, store, owner, product, make_customer):
    customer = make_customer()
    sale(store, owner, product, customer, quantity=2)
    response = api("delete", f"{CUSTOMERS}/rules/{SPEND}/")
    assert response.status_code == 200, response.content
    fresh = store.__class__(store.workspace)
    assert fresh.get(CUSTOMERS, customer.id).values[SPEND] == "1000.00"
    assert fresh.queryset(CUSTOMERS).get(id=customer.id).data[SPEND] == "1000.00"
    spend = next(f for f in response.json()["fields"] if f["id"] == SPEND)
    assert spend["rule"] is None


def test_rules_that_cant_work_are_refused_in_plain_words(api, store):
    url = f"{SALES}/rules/{TOTAL}/preview/"
    assert "itself" in api("post", url, {"formula": "=[Total]*2"}).json()["details"]["formula"][0]
    bad = api("post", url, {"formula": "=[Nothing]*2"})
    assert bad.status_code == 400 and "isn't there" in str(bad.json())


def test_confirming_an_ai_rule(api, store, workspace):
    from apps.schema_registry import registry

    doc = worked_out_doc()
    sales = next(t for t in doc["tables"] if t["id"] == SALES)
    next(f for f in sales["fields"] if f["id"] == TOTAL)["rule"]["origin"] = "ai"
    registry.publish(registry.create_draft(workspace, doc))
    response = api("post", f"{SALES}/rules/{TOTAL}/confirm/")
    assert response.status_code == 200, response.content
    total = next(f for f in response.json()["fields"] if f["id"] == TOTAL)
    assert total["origin"] == "manual"


def test_only_owners_and_admins_change_rules(client, store, workspace, make_user):
    editor = make_user()
    Membership.objects.create(workspace=workspace, user=editor, role=Role.EDITOR)
    client.force_login(editor)
    response = client.get(f"/api/workspaces/{workspace.id}/tables/{SALES}/rules/")
    assert response.status_code == 403


def ai_doc():
    doc = worked_out_doc()
    sales = next(t for t in doc["tables"] if t["id"] == SALES)
    for f in sales["fields"]:
        if f["id"] in ("fld_sale_unit_price", TOTAL):
            f["rule"]["origin"] = "ai"
    return doc


@pytest.mark.parametrize("published_ssd", [ai_doc()])
def test_ai_rules_are_checked_on_the_first_records(api, store, owner, product):
    from apps.notifications.models import Notification
    from apps.storage.models import RuleCheck

    for _ in range(4):
        sale(store, owner, product, quantity=2)
    assert not Notification.objects.filter(kind="rule_check").exists()
    sale(store, owner, product, quantity=2, fld_sale_unit_price="480.00")
    price = RuleCheck.objects.get(field_id="fld_sale_unit_price")
    assert (price.status, price.agreed, price.differed) == ("differed", 4, 1)
    titles = set(Notification.objects.filter(kind="rule_check").values_list("title", flat=True))
    assert titles == {"Check how Unit price is worked out", "Is Total worked out right?"}
    body = Notification.objects.get(title__startswith="Check how").body
    assert "worked out as 500.00, entered 480.00" in body
    # The settings page says how the check went; confirming settles it.
    total = next(f for f in api("get", f"{SALES}/rules/").json()["fields"] if f["id"] == TOTAL)
    assert total["check"]["status"] == "asked"
    api("post", f"{SALES}/rules/{TOTAL}/confirm/")
    assert RuleCheck.objects.get(field_id=TOTAL).status == "checked"
    sale(store, owner, product, quantity=2)  # later records aren't counted
    assert RuleCheck.objects.get(field_id="fld_sale_unit_price").agreed == 4


@pytest.mark.parametrize("published_ssd", [ai_doc()])
def test_first_records_that_keep_the_value_check_the_rule(store, owner, product):
    from apps.storage.models import RuleCheck

    for _ in range(5):
        sale(store, owner, product, quantity=2)
    assert RuleCheck.objects.get(field_id="fld_sale_unit_price").status == "checked"


def _payments_without_rule():
    from apps.storage.tests.test_worked_out import PAYMENTS, link_fill_doc

    doc = link_fill_doc()
    payments = next(t for t in doc["tables"] if t["id"] == PAYMENTS)
    next(f for f in payments["fields"] if f["id"] == "fld_payment_customer").pop("rule")
    return doc


@pytest.mark.parametrize("published_ssd", [_payments_without_rule()])
def test_a_link_rule_by_name_fills_existing_records(api, store, owner, product, make_customer):
    from apps.storage.tests.test_worked_out import PAYMENTS, pay

    ada = make_customer()
    payment = pay(store, owner, sale(store, owner, product, ada))
    url = f"{PAYMENTS}/rules/fld_payment_customer/"
    preview = api("post", url + "preview/", {"formula": "=[Sale].[Customer]"})
    assert preview.status_code == 200, preview.content
    assert preview.json() == {"words": "Customer of the sale", "kind": "fill"}
    assert api("put", url, {"formula": "=[Sale].[Customer]"}).status_code == 200
    fresh = store.__class__(store.workspace)
    assert fresh.get(PAYMENTS, payment.id).values["fld_payment_customer"] == str(ada.id)
