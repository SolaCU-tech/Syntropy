"""Turn the owner's spreadsheet formulas into worked-out field rules (ADR-32).

The design (tables, fields, links and which file column feeds which field) comes first. Then
each formula column is read in column names (``apps.ingestion.formulas``) and its columns are
found in the design: a column of the same table, a column of a table this one links to (the
link becomes ``via``), or the rows of a table that links here (a total). The result is an SSD
rule on the field, in plain words at review ("Worked out from your formula").

A formula that can't be turned into a rule leaves the field as it was (typed in), with a note
at review saying why. Every rule is checked by parsing the whole SSD before it is kept, so a
rule can never break the design. Nothing here knows any business words.
"""

import copy
import re
from decimal import Decimal
from typing import Any

from apps.ingestion.formulas import Context, Untranslatable, translate, translate_named
from apps.ingestion.profiling import column_letter
from apps.schema_registry.ssd import SSDValidationError, make_machine_key, new_id, parse_ssd
from apps.schema_registry.ssd import rules as rule_lang

from .rule_check import RowChecker

NUMERIC = ("integer", "decimal")


def _norm(text: str | None) -> str:
    return re.sub(r"[\s._-]+", " ", (text or "").casefold()).strip()


class Unresolved(Exception):
    """A formula column we couldn't place in the design. The message is plain words."""


class _Resolver:
    def __init__(self, document: dict[str, Any], plan: dict[str, dict[str, Any]]):
        self.doc = document
        self.plan = plan
        self.tables = {t["id"]: t for t in document["tables"]}
        self.fields = {f["id"]: (t, f) for t in document["tables"] for f in t["fields"]}
        self.rels = {r["from_field"]: r for r in document["relationships"]}
        # (sheet, column) -> fields fed by it, in design order.
        self.columns: dict[tuple[str, str], list[str]] = {}
        for m in document["source_mappings"]:
            if m.get("count"):
                continue  # a number read from the column's words, not the column itself
            self.columns.setdefault((_norm(m.get("sheet")), _norm(m["column"])), []).append(
                m["field"]
            )
        mapped = {m["field"] for m in document["source_mappings"]}
        for tid, p in plan.items():
            if tid not in self.tables or not p.get("source_sheet"):
                continue
            for f in self.tables[tid]["fields"]:
                if f["id"] not in mapped:
                    key = (_norm(p["source_sheet"]), _norm(f["label"]))
                    self.columns.setdefault(key, []).append(f["id"])

    # Where a sheet's rows live, and where a column lives.

    def row_table(self, sheet: str) -> dict[str, Any] | None:
        """The table whose records are the rows of ``sheet`` (one record per row first)."""
        tables = [
            self.tables[tid]
            for tid, p in self.plan.items()
            if _norm(p.get("source_sheet")) == _norm(sheet) and tid in self.tables
        ]
        tables.sort(key=lambda t: self.plan[t["id"]].get("one_record_per") != "row")
        return tables[0] if tables else None

    def fields_of(self, sheet: str, column: str) -> list[tuple[dict, dict]]:
        return [self.fields[f] for f in self.columns.get((_norm(sheet), _norm(column)), [])]

    def links_from(self, table: dict[str, Any]) -> list[tuple[dict, dict]]:
        """Reference fields of ``table`` with the table each links to."""
        out = []
        for f in table["fields"]:
            rel = self.rels.get(f["id"])
            if rel is not None and not rel.get("to_field"):
                out.append((f, self.tables[rel["to_table"]]))
        return out

    def place(self, table: dict[str, Any], sheet: str, column: str) -> dict[str, Any]:
        """A column of this row as a rule reference from ``table``: its own field, or a field
        of a record it links to."""
        found = self.fields_of(sheet, column)
        for t, f in found:
            if t["id"] == table["id"]:
                return {"field": f["id"]}
        for link, target in self.links_from(table):
            for t, f in found:
                if t["id"] == target["id"]:
                    return {"field": f["id"], "via": link["id"]}
        raise Unresolved(f"'{column}' isn't part of {table['label']}")

    def link_for(self, table: dict[str, Any], sheet: str, column: str) -> tuple[dict, dict]:
        """The link this row uses for a lookup by ``column`` (a reference field)."""
        for t, f in self.fields_of(sheet, column):
            if f["type"] == "reference" and t["id"] == table["id"]:
                rel = self.rels.get(f["id"])
                if rel is not None and not rel.get("to_field"):
                    return f, self.tables[rel["to_table"]]
        raise Unresolved(f"'{column}' isn't a link in {table['label']}")


def apply_formula_rules(
    document: dict[str, Any],
    plan: dict[str, dict[str, Any]],
    sources: list[Any],
    *,
    currency: str,
    ai_rules: list[tuple[str, str, str, str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Add a rule to every formula column the design can place, then to the fields the AI
    says are worked out (``ai_rules``: table id, field id, sheet, column, formula in column
    names). Changes ``document`` in place.

    Returns (assumptions, notes, flags): what was worked out, formulas kept as typed columns,
    and AI rules the file's rows contradict (the owner decides).
    """
    letters = {s.sheet: s.letters for s in sources}
    assumptions: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    pending: list[tuple[Any, str, str, int]] = []
    for s in sources:
        for header, (text, row) in s.formulas.items():
            if header in getattr(s, "varying", ()):
                # One rule can't hold a formula that changes from row to row ("=18*F2", then
                # "=14*F3"): each row's value was worked out from its own formula.
                if _resolver_has(document, s.sheet, header):
                    notes.append(
                        _note(
                            s,
                            header,
                            "its formula is different on different rows, so "
                            "each row's value was worked out from its own formula",
                        )
                    )
                continue
            pending.append((s, header, text, row))
    # Rules read each other (a gross profit reads a revenue); later passes place what an
    # earlier one made possible.
    for _ in range(3):
        retry = []
        for source, header, text, row in pending:
            outcome = _one(document, plan, source, header, text, row, letters, currency)
            if outcome is None:
                continue
            kind, payload = outcome
            if kind == "added":
                assumptions.append(payload)
            elif kind == "retry":
                retry.append((source, header, text, row))
            else:
                notes.append(payload)
        if len(retry) == len(pending):
            break
        pending = retry
    for source, header, _text, _row in pending:
        notes.append(_note(source, header, "it reads columns we couldn't place"))
    flags: list[dict[str, Any]] = []
    checker = RowChecker(sources)
    waiting = list(ai_rules or [])
    for _ in range(3):
        retry = []
        for item in waiting:
            outcome = _one_ai(document, plan, sources, item, checker, currency)
            if outcome is None:
                continue
            kind, payload = outcome
            if kind == "added":
                assumptions.append(payload)
            elif kind == "flag":
                flags.append(payload)
            elif kind == "retry":
                retry.append(item)
            else:
                notes.append(payload)
        if len(retry) == len(waiting):
            break
        waiting = retry
    return assumptions, notes, flags


def _resolver_has(document: dict[str, Any], sheet: str, header: str) -> bool:
    return any(
        _norm(m.get("sheet")) == _norm(sheet) and _norm(m["column"]) == _norm(header)
        for m in document["source_mappings"]
    )


def _note(source: Any, header: str, reason: str) -> dict[str, Any]:
    return {
        "kind": "formula_kept",
        "sheet": source.sheet,
        "column": header,
        "message": f"'{header}' in {source.sheet} has a formula we didn't turn into a "
        f"worked-out value ({reason}), so it is typed in.",
    }


def _one(document, plan, source, header, text, row, letters, currency):
    resolver = _Resolver(document, plan)
    targets = resolver.fields_of(source.sheet, header)
    if not targets:
        table = resolver.row_table(source.sheet)
        if table is None:
            return None  # a summary sheet, not part of the design
        try:
            rule = translate(text, Context(source.sheet, row, letters))
        except Untranslatable:
            return None
        field = _add_field(document, table, source, header)
        resolver = _Resolver(document, plan)
        targets = [(table, field)]
    table, field = targets[0]
    if field.get("rule") or field.get("balance"):
        return None
    try:
        rule = translate(text, Context(source.sheet, row, letters))
        ssd_rule = _resolve(resolver, table, source.sheet, rule)
    except Untranslatable as exc:
        return ("note", _note(source, header, str(exc)))
    except Unresolved as exc:
        return ("retry", str(exc))

    installed = _install(document, table, field, ssd_rule, currency)
    if installed is None:
        return ("note", _note(source, header, "it didn't fit the design"))
    target, words = installed
    return (
        "added",
        {
            "kind": "worked_out",
            "table": table["label"],
            "field": target["label"],
            "field_id": target["id"],
            "origin": "formula",
            "rule": target["rule"],
            "undoable": True,
            "message": f"{target['label']} in {table['label']} is worked out from your "
            f"formula: {words}.",
        },
    )


def _install(document, table, field, ssd_rule, currency, *, keep=True):
    """Put ``ssd_rule`` on the field if the whole design still parses. Returns the field (in
    the new document) and the rule in plain words, or None when it doesn't fit. With
    ``keep=False`` the document is left as it was (a rule the owner must agree to first)."""
    candidate = copy.deepcopy(document)
    target = next(
        f
        for t in candidate["tables"]
        if t["id"] == table["id"]
        for f in t["fields"]
        if f["id"] == field["id"]
    )
    _fit(target, ssd_rule, currency, candidate)
    try:
        parse_ssd(candidate)
    except SSDValidationError:
        return None
    words = describe(candidate, table["id"], target)
    if not keep:
        return target, words
    target["description"] = f"Worked out: {words}."[:500]
    document.clear()
    document.update(candidate)
    return target, words


def _one_ai(document, plan, sources, item, checker, currency):
    """One rule the AI proposed for a value the file doesn't work out itself."""
    table_id, field_id, sheet, column, text = item
    resolver = _Resolver(document, plan)
    found = resolver.fields.get(field_id)
    if found is None:
        return None
    table, field = found
    if field.get("rule") or field.get("balance"):
        return None
    try:
        rule = _translate_ai(resolver, sources, plan, table, sheet, text)
        ssd_rule = _resolve(resolver, table, sheet, rule)
    except Untranslatable as exc:
        return (
            "note",
            {
                "kind": "formula_kept",
                "sheet": sheet,
                "column": column,
                "message": f"We thought {field['label']} in {table['label']} might be worked "
                f"out, but couldn't read how ({exc}), so it is typed in.",
            },
        )
    except Unresolved:
        return ("retry", None)

    check = checker.check(rule, sheet, column)
    ssd_rule["origin"] = "data" if check.agrees else "ai"
    excepted = _with_exception(resolver, table, sheet, column, rule, check, checker)
    if excepted is not None:
        rule, ssd_rule, check, exception = excepted
    else:
        exception = None
    if check.mismatches:
        installed = _install(document, table, field, ssd_rule, currency, keep=False)
        if installed is None:
            return None
        target, words = installed
        rows = ", ".join(str(n) for n in check.mismatches[:5])
        more = " and others" if len(check.mismatches) > 5 else ""
        effect = (
            "your file's values are kept and the ones that differ are marked as changed by hand"
            if ssd_rule["kind"] == "fill"
            else "worked-out values replace your file's"
        )
        return (
            "flag",
            {
                "kind": "rule_mismatch",
                "table": table["label"],
                "field": field["label"],
                "field_id": field["id"],
                "rule": target["rule"],
                # For the AI that may explain the rows (ADR-34 phase 6).
                "table_id": table["id"],
                "sheet": sheet,
                "column": column,
                "formula": text,
                "rows": check.mismatches,
                "checked": check.checked,
                "message": f"We think {field['label']} in {table['label']} is {words}, but "
                f"{len(check.mismatches)} of {check.checked} rows in {sheet} don't match "
                f"(row {rows}{more}). Use this rule ({effect}), or keep "
                f"{field['label']} typed in?",
            },
        )
    installed = _install(document, table, field, ssd_rule, currency)
    if installed is None:
        return None
    target, words = installed
    if exception is not None:
        named = resolver.fields_of(sheet, exception.column)
        label = named[0][1]["label"] if named else exception.column
        how = (
            f"we checked it against your {check.checked} rows in {sheet}: all agree, "
            f"and the {exception.rows} where {label} is {exception.value} "
            f"hold {_shown(exception.result)}"
        )
    elif check.agrees:
        how = f"we checked it against your {check.checked} rows in {sheet} and all agree"
    else:
        how = "your file has no values to check it against yet, so this is the AI's reasoning"
    return (
        "added",
        {
            "kind": "worked_out",
            "table": table["label"],
            "field": target["label"],
            "field_id": target["id"],
            "origin": ssd_rule["origin"],
            "rule": target["rule"],
            "undoable": True,
            "message": f"{target['label']} in {table['label']} is worked out: {words} ({how}).",
        },
    )


def _translate_ai(resolver, sources, plan, table, sheet, text):
    """A rule the AI wrote in column names, read against the design (a sheet may be named
    by its table, a column by a field's label)."""
    letters = _letters_with_new_fields(resolver, sources)
    # The AI may name a sheet by the table read from it ("Appointments" for appointments);
    # a table's rows come first when two tables read one sheet.
    # Columns may be named by field labels too (Sale items![Receipt] for "Receipt No").
    aliases: dict[str, str] = {}
    field_names: dict[str, dict[str, str]] = {}
    for tid, p in sorted(plan.items(), key=lambda kv: kv[1].get("one_record_per") == "row"):
        if tid in resolver.tables and p.get("source_sheet"):
            label = resolver.tables[tid]["label"]
            aliases[label] = p["source_sheet"]
            field_names[label] = _source_columns(resolver, resolver.tables[tid])
    field_names[""] = _source_columns(resolver, table)
    split = plan.get(table["id"], {}).get("one_record_per") == "distinct_title"
    return translate_named(
        text, sheet, letters, aliases=aliases, field_names=field_names, split=split
    )


# --- An AI's explanation of the rows a rule doesn't fit (ADR-34 phase 6) --------------------

MAX_BRANCHES = 3


def apply_explanation(
    document: dict[str, Any],
    plan: dict[str, dict[str, Any]],
    sources: list[Any],
    flag: dict[str, Any],
    formula: str,
    reason: str,
    *,
    currency: str,
) -> dict[str, Any] | None:
    """Try an AI's corrected rule for a ``rule_mismatch`` flag. Code, not the AI, decides:
    the rule is kept only when it fits *every* row the first rule was checked on, reads no
    value of its own column, and each condition it adds holds on at least MIN_EXCEPTIONS
    rows of a column of a few kinds (a status, a type), so it can't single rows out. Then it
    is installed (changing ``document``) and returned as an undoable assumption; else None
    and the owner is asked, as before."""
    resolver = _Resolver(document, plan)
    found = resolver.fields.get(flag["field_id"])
    if found is None:
        return None
    table, field = found
    if field.get("rule") or field.get("balance"):
        return None
    sheet, column = flag["sheet"], flag["column"]
    try:
        rule = _translate_ai(resolver, sources, plan, table, sheet, formula)
    except Untranslatable:
        return None
    if rule["kind"] == "total" or _norm(column) in _row_columns(rule.get("expr")):
        return None
    checker = RowChecker(sources)
    check = checker.check(rule, sheet, column)
    if not check.agrees or check.checked < int(flag.get("checked") or 0):
        return None
    if not _fair_conditions(checker, sheet, rule.get("expr")):
        return None
    try:
        ssd_rule = _resolve(resolver, table, sheet, rule)
    except (Untranslatable, Unresolved):
        return None
    ssd_rule["origin"] = "data"
    installed = _install(document, table, field, ssd_rule, currency)
    if installed is None:
        return None
    target, words = installed
    why = reason.strip().rstrip(".")
    return {
        "kind": "worked_out",
        "table": table["label"],
        "field": target["label"],
        "field_id": target["id"],
        "origin": "data",
        "rule": target["rule"],
        "undoable": True,
        "explained": {"rows": flag.get("rows") or [], "reason": why},
        "message": f"{target['label']} in {table['label']} is worked out: {words} "
        f"({why + '; ' if why else ''}we checked it against your {check.checked} rows in "
        f"{sheet} and all agree).",
    }


def _row_columns(node: Any) -> set[str]:
    """The columns of this row a rule reads (not through a lookup into another sheet)."""
    out: set[str] = set()
    if isinstance(node, list):
        for n in node:
            out |= _row_columns(n)
    elif isinstance(node, dict):
        if "col" in node and "lookup" not in node:
            out.add(_norm(node["col"]))
        for k, v in node.items():
            if k != "lookup":
                out |= _row_columns(v)
    return out


def _fair_conditions(checker: RowChecker, sheet: str, expr: Any) -> bool:
    """Each condition of the rule holds on enough rows, and a comparison with a fixed value
    is on a column of a few kinds: otherwise a rule could name the odd rows one by one."""
    from .rule_check import MAX_KINDS, MIN_EXCEPTIONS, _as_fields, cell_value

    own = checker.sheet(sheet)
    branches = list(_branches(expr))
    if len(branches) > MAX_BRANCHES:
        return False
    for when in branches:
        for test in _comparisons(when):
            left, right = test.get("left") or {}, test.get("right") or {}
            if "col" not in left or "lookup" in left:
                continue
            fixed = "values" in test or "col" not in right
            if test["is"] in ("eq", "ne", "in", "not_in") and fixed:
                try:
                    i = own.col(left["col"])
                except KeyError:
                    return False
                kinds = {
                    str(cell_value(r[i] if i < len(r) else "")).casefold()
                    for r in own.source.rows
                    if cell_value(r[i] if i < len(r) else "") is not None
                }
                if not 1 < len(kinds) <= MAX_KINDS or len(kinds) * 2 > len(own.source.rows):
                    return False
        try:
            holds = sum(
                1
                for row in own.source.rows
                if rule_lang.test(_as_fields(when), checker._lookup(own, row))
            )
        except (KeyError, ArithmeticError):
            return False
        if holds < MIN_EXCEPTIONS:
            return False
    return True


def _branches(node: Any):
    if isinstance(node, list):
        for n in node:
            yield from _branches(n)
    elif isinstance(node, dict):
        if isinstance(node.get("if"), list):
            for case in node["if"]:
                yield case["when"]
                yield from _branches(case.get("then"))
            yield from _branches(node.get("else"))
            return
        for v in node.values():
            yield from _branches(v)


def _comparisons(cond: Any):
    if not isinstance(cond, dict):
        return
    for key in ("all", "any"):
        if key in cond:
            for c in cond[key]:
                yield from _comparisons(c)
            return
    if "not" in cond:
        yield from _comparisons(cond["not"])
        return
    if "is" in cond:
        yield cond


def _with_exception(resolver, table, sheet, column, rule, check, checker):
    """A rule most rows fit, where the rows it doesn't fit are all one kind of row (every
    cancelled waybill has 0 owed): the rule with that exception, when it then fits every
    row. None when no single value of another column explains them all, or more than one
    could (the owner decides, as before). Nothing here knows any business words."""
    if rule["kind"] == "total" or not check.mismatches:
        return None
    found = checker.exceptions(rule, sheet, column, check)
    if len(found) > 1:
        # Prefer a column the design reads as a list of choices (a status, a type).
        choices = [
            e
            for e in found
            if any(f["type"] == "enum" for _t, f in resolver.fields_of(sheet, e.column))
        ]
        found = choices
    if len(found) != 1:
        return None
    exception = found[0]
    result = exception.result
    then = {"number": format(result, "f")} if isinstance(result, Decimal) else {"text": result}
    excepted = {
        **rule,
        "expr": {
            "if": [
                {
                    "when": {
                        "left": {"col": exception.column},
                        "is": "eq",
                        "right": {"text": exception.value},
                    },
                    "then": then,
                }
            ],
            "else": rule["expr"],
        },
    }
    again = checker.check(excepted, sheet, column)
    if not again.agrees:
        return None
    try:
        ssd_rule = _resolve(resolver, table, sheet, excepted)
    except (Untranslatable, Unresolved):
        return None
    ssd_rule["origin"] = "data"
    return excepted, ssd_rule, again, exception


def _shown(value: Any) -> str:
    if isinstance(value, Decimal):
        return f"{value.normalize():,f}" if value == value.to_integral() else f"{value:,}"
    return f"“{value}”"


def _source_columns(resolver: _Resolver, table: dict[str, Any]) -> dict[str, str]:
    """A table's field labels -> the file columns they are read from."""
    own = {f["id"]: f["label"] for f in table["fields"]}
    return {
        own[m["field"]]: m["column"]
        for m in resolver.doc["source_mappings"]
        if m["field"] in own and m.get("column") and not m.get("count")
    }


def _letters_with_new_fields(resolver: _Resolver, sources) -> dict[str, dict[str, str]]:
    """Sheet column letters, plus made-up letters for fields the AI added (no file column),
    so a rule can read another worked-out field by name."""
    letters = {s.sheet: dict(s.letters) for s in sources}
    by_norm = {_norm(name): name for name in letters}
    extra = 16000
    for (sheet, label), field_ids in resolver.columns.items():
        name = by_norm.get(sheet)
        if name is None:
            continue
        headers = {_norm(h) for h in letters[name].values()}
        if label in headers:
            continue
        _t, f = resolver.fields[field_ids[0]]
        letters[name][column_letter(extra)] = f["label"]
        extra += 1
    return letters


def _add_field(document, table, source, header) -> dict[str, Any]:
    """A formula column the design left out (often empty: the file had no saved results)."""
    keys = {f["key"] for f in table["fields"]}
    label = re.sub(r"[_]+", " ", header).strip()
    label = re.sub(r"\s+(NGN|USD|GBP|EUR|KES|GHS|ZAR)$", "", label, flags=re.IGNORECASE)
    field = {
        "id": new_id("field"),
        "key": make_machine_key(label, keys),
        "label": label[:120] or header[:120],
        "type": "decimal",
        "scale": 2,
        "provenance": {"origin": "import", "source_file": source.file, "source_column": header},
    }
    table["fields"].append(field)
    document["source_mappings"].append(
        {
            "id": new_id("mapping"),
            "source_file": source.file,
            "sheet": source.sheet,
            "column": header,
            "table": table["id"],
            "field": field["id"],
            "transform": "parse_decimal",
        }
    )
    return field


# Placing a rule's columns in the design.


def _resolve(r: _Resolver, table: dict, sheet: str, rule: dict) -> dict[str, Any]:
    if rule["kind"] == "total":
        return _resolve_total(r, table, sheet, rule)
    expr = _expr(r, table, sheet, rule["expr"])
    has_via = any(ref.via for ref in rule_lang.refs(expr))
    # A value read from a linked record is kept as it was on the day (ADR-32, prices on the
    # day); arithmetic on the record's own values stays live.
    return {"kind": "fill" if has_via else "formula", "expr": expr, "origin": "formula"}


def _expr(r: _Resolver, table: dict, sheet: str, node: dict) -> dict[str, Any]:
    if "col" in node:
        if "lookup" in node:
            look = node["lookup"]
            link, target = r.link_for(table, sheet, look["match"])
            for t, f in r.fields_of(look["sheet"], node["col"]):
                if t["id"] == target["id"]:
                    return {"field": f["id"], "via": link["id"]}
            raise Unresolved(f"'{node['col']}' isn't part of {target['label']}")
        return r.place(table, sheet, node["col"])
    if "op" in node:
        out = {"op": node["op"], "args": [_expr(r, table, sheet, a) for a in node["args"]]}
        if "places" in node:
            out["places"] = node["places"]
        return out
    if "if" in node:
        return {
            "if": [
                {
                    "when": _cond(r, table, sheet, c["when"]),
                    "then": _expr(r, table, sheet, c["then"]),
                }
                for c in node["if"]
            ],
            "else": _expr(r, table, sheet, node["else"]),
        }
    return dict(node)


def _cond(r: _Resolver, table: dict, sheet: str, cond: dict) -> dict[str, Any]:
    for key in ("all", "any"):
        if key in cond:
            return {key: [_cond(r, table, sheet, c) for c in cond[key]]}
    if "not" in cond:
        return {"not": _cond(r, table, sheet, cond["not"])}
    out = {"left": _expr(r, table, sheet, cond["left"]), "is": cond["is"]}
    if "right" in cond:
        out["right"] = _expr(r, table, sheet, cond["right"])
    return _enum_keys(r, out)


def _enum_keys(r: _Resolver, cond: dict) -> dict[str, Any]:
    """Compare an enum field by its option key: "Cancelled" -> "cancelled"."""
    left, right = cond.get("left", {}), cond.get("right", {})
    if "field" not in left or "text" not in right:
        return cond
    field = r.fields[left["field"]][1]
    if field["type"] != "enum":
        return cond
    key = _option_key(field, right["text"])
    if key is None:
        raise Untranslatable(f"'{right['text']}' isn't one of the choices for {field['label']}")
    if cond["is"] in ("eq", "ne"):
        return {"left": left, "is": "in" if cond["is"] == "eq" else "not_in", "values": [key]}
    return cond


def _option_key(field: dict, text: str) -> str | None:
    for o in field.get("options") or []:
        if _norm(o["label"]) == _norm(text) or _norm(o["key"]) == _norm(text):
            return o["key"]
    return None


def _resolve_total(r: _Resolver, table: dict, sheet: str, rule: dict) -> dict[str, Any]:
    source_table = r.row_table(rule["sheet"])
    if source_table is None:
        raise Unresolved(f"{rule['sheet']} isn't part of the design")
    # The rows link here through the key column: directly, or through a record in between
    # (an item links to its receipt, and the receipt to the customer).
    via = then = None
    for t, f in r.fields_of(rule["sheet"], rule["key"]):
        rel = r.rels.get(f["id"])
        if f["type"] != "reference" or rel is None or rel["to_table"] != table["id"]:
            continue
        if t["id"] == source_table["id"]:
            via = f["id"]
            break
        for link, target in r.links_from(source_table):
            if target["id"] == t["id"]:
                via, then = link["id"], f["id"]
                break
        if via:
            break
    if via is None:
        raise Unresolved(f"{rule['sheet']} doesn't link to {table['label']} by '{rule['key']}'")
    out: dict[str, Any] = {"kind": "total", "via": via, "agg": rule["agg"], "origin": "formula"}
    if then is not None:
        out["then"] = then
    if "of" in rule:
        out["of"] = _expr(r, source_table, rule["sheet"], rule["of"])
    if rule["agg"] == "latest":
        dates = [f for f in source_table["fields"] if f["type"] in ("date", "datetime")]
        if len(dates) == 1:
            out["order_by"] = dates[0]["id"]
    if "where" in rule:
        out["where"] = _cond(r, source_table, rule["sheet"], rule["where"])
    return out


def _fit(
    field: dict[str, Any],
    rule: dict[str, Any],
    currency: str,
    document: dict[str, Any] | None = None,
) -> None:
    """Make the field fit its rule: live values aren't required or unique; numbers and
    choices get the right type."""
    field["rule"] = rule
    if field["type"] == "reference":
        return  # a link copied from a linked record's link: it stays a link
    if rule["kind"] != "fill":
        field["required"] = False
        field["unique"] = False
        field.pop("default", None)
    if rule["kind"] == "total" and rule["agg"] == "count":
        _retype(field, "integer")
        return
    if rule["kind"] == "total" and rule["agg"] == "latest":
        source = _field_in(document, (rule.get("of") or {}).get("field"))
        kind = source["type"] if source and source["type"] in NUMERIC else "text"
        if field["type"] != kind:
            _retype(field, kind)
        return
    expr = rule.get("of") if rule["kind"] == "total" else rule["expr"]
    leaves = list(rule_lang.results(expr)) if expr else []
    texts = [leaf["text"] for leaf in leaves if "text" in leaf]
    if texts and len(texts) == len(leaves):
        options, keys = [], set()
        for text in dict.fromkeys(texts):
            key = make_machine_key(text, keys)
            keys.add(key)
            options.append({"key": key, "label": text[:120]})
        _retype(field, "enum", options=options)
        _rekey(expr, {o["label"]: o["key"] for o in options})
    elif leaves and all(_is_text(leaf, document) for leaf in leaves):
        # A copied name or code: the field holds text.
        if field["type"] not in ("text", "enum") or field["type"] == "enum" and texts:
            _retype(field, "text")
    elif field["type"] not in NUMERIC:
        _retype(field, "decimal")


def _is_text(leaf: dict[str, Any], document: dict[str, Any] | None) -> bool:
    if "text" in leaf:
        return True
    if "field" in leaf:
        found = _field_in(document, leaf["field"])
        return found is not None and found["type"] not in NUMERIC
    return False


def fit_rule(
    field: dict[str, Any],
    rule: dict[str, Any],
    currency: str,
    document: dict[str, Any] | None = None,
) -> None:
    """Put an already fitted rule back on a field (the owner chose it at review)."""
    _fit(field, copy.deepcopy(rule), currency, document)


def _field_in(document: dict[str, Any] | None, field_id: str | None) -> dict[str, Any] | None:
    if document is None or field_id is None:
        return None
    for t in document["tables"]:
        for f in t["fields"]:
            if f["id"] == field_id:
                return f
    return None


def _rekey(expr: dict, keys: dict[str, str]) -> None:
    for leaf in rule_lang.results(expr):
        if "text" in leaf:
            leaf["text"] = keys[leaf["text"]]


def _retype(field: dict[str, Any], kind: str, *, options: list | None = None) -> None:
    if field["type"] == kind and kind != "enum":
        return
    for extra in (
        "max_length",
        "min_value",
        "max_value",
        "precision",
        "scale",
        "currency",
        "options",
        "display_format",
    ):
        field.pop(extra, None)
    if field.get("display_role") not in (None, "quantity") or kind not in NUMERIC:
        field.pop("display_role", None)
    field["type"] = kind
    if kind == "decimal":
        field["scale"] = 2
    if kind == "enum":
        field["options"] = options or []
        field["display_role"] = "status"


# Plain words.


def describe(document: dict[str, Any], table_id: str, field: dict[str, Any]) -> str:
    fields = {f["id"]: (t, f) for t in document["tables"] for f in t["fields"]}
    rule = field["rule"]

    def name(ref: rule_lang.Ref) -> str:
        label = fields[ref.field][1]["label"] if ref.field in fields else ref.field
        if ref.via and ref.via in fields:
            return f"{label} of the {fields[ref.via][1]['label'].lower()}"
        return label

    labels = {o["key"]: o["label"] for _t, f in fields.values() for o in f.get("options") or []}

    def option(key: str) -> str:
        return labels.get(key, key)

    if rule["kind"] == "total":
        source = fields[rule["via"]][0]
        what = {
            "sum": "the total of",
            "count": "how many",
            "avg": "the average of",
            "min": "the smallest",
            "max": "the largest",
            "latest": "the latest",
        }[rule["agg"]]
        of = rule_lang.describe(rule["of"], name) if rule.get("of") else source["label"].lower()
        text = f"{what} {of} in {source['label']}"
        if rule.get("where"):
            words = rule_lang.describe_cond(rule["where"], name, option)
            text += f", counting only those where {words}"
        return text
    return rule_lang.describe(rule["expr"], name, option)
