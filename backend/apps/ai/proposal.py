"""The schema proposal contract and how the backend turns it into an SSD (spec section 7).

The model never writes an SSD directly. It returns a small, constrained *proposal*: tables
with plain labels, fields with a kind and the source column they come from, and links named
by the target table's label. The backend then assigns immutable IDs and safe machine keys,
fills in types, scales and currency, builds relationships and source mappings, and validates
the result as an SSD. Anything the proposal gets wrong structurally is either repaired and
listed as an assumption, or raised as a design flag for the owner; it is never silently
accepted.
"""

import re
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from apps.ingestion import cells
from apps.ingestion.counts import counts, kinds_in, only_kind, same_kind
from apps.schema_registry.record_numbers import add_record_number, needs_record_number
from apps.schema_registry.ssd import make_machine_key, new_id
from apps.schema_registry.ssd.models import MAX_ENUM_OPTIONS
from apps.schema_registry.stock import add_stock_tracking

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

FieldKind = Literal[
    "text", "integer", "decimal", "money", "boolean", "date", "datetime", "enum", "link"
]
Role = Literal["title", "money", "quantity", "status", "date"]
StarterKey = Literal["sales_summary", "top_products", "who_owes", "stock_levels", "expenses"]

MONEY_SCALE = 2
MONEY_PRECISION = 18
DECIMAL_SCALE = 4
DECIMAL_PRECISION = 18


class _Lenient(BaseModel):
    # Extra keys from the model are ignored rather than fatal; everything we use is checked.
    model_config = ConfigDict(extra="ignore", frozen=True)


class OptionLabel(_Lenient):
    value: ShortText  # as written in the file, e.g. "p"
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class ProposedField(_Lenient):
    label: ShortText
    kind: FieldKind
    source_column: ShortText | None = None
    required: bool = False
    unique: bool = False
    role: Role | None = None
    options: Annotated[list[ShortText], Field(max_length=100)] | None = None
    links_to: ShortText | None = None
    link_sentence: ShortText | None = None
    description: LongText | None = None
    # How the value is worked out from other values (ADR-32), as a spreadsheet formula
    # written in column names: "=[Qty]*[Unit price]". Trusted code reads and checks it.
    worked_out: LongText | None = None
    # Plain labels for an enum's codes ("p" -> "Paid"), when the business makes them clear.
    option_labels: Annotated[list[OptionLabel], Field(max_length=100)] | None = None
    # A number read from words in source_column: how many ``count_word`` a cell such as
    # "5 ripe 5 unripe" says; "all ripe" is the whole of ``count_total_column``.
    count_word: ShortText | None = None
    count_total_column: ShortText | None = None


class ProposedTable(_Lenient):
    label: ShortText
    description: LongText | None = None
    icon: Annotated[str, StringConstraints(max_length=64)] | None = None
    source_file: ShortText | None = None
    source_sheet: ShortText | None = None
    one_record_per: Literal["row", "distinct_title"] = "row"
    fields: Annotated[list[ProposedField], Field(min_length=1, max_length=60)]
    # Sheet rows that are not records (a subtotal, a heading inside the data), and why.
    skip_rows: Annotated[list[int], Field(max_length=200)] | None = None
    skip_reason: LongText | None = None
    # The ready-made reports that fit this table; None: worked out from the structure.
    starter_reports: list[StarterKey] | None = None


class Proposal(_Lenient):
    abstain: bool = False
    abstain_reason: LongText | None = None
    business_summary: LongText = ""
    # What the owner asked for in their own words, and how the design follows it.
    owner_requests: Annotated[list[LongText], Field(max_length=20)] = []
    tables: Annotated[list[ProposedTable], Field(max_length=30)] = []
    assumptions: Annotated[list[LongText], Field(max_length=30)] = []
    # Sheets with rows that are deliberately not tables ("Summary: totals of the other
    # sheets"), so a missing sheet is never silent.
    left_out_sheets: Annotated[list[LongText], Field(max_length=50)] = []
    confidence: Annotated[float, Field(ge=0, le=1)] = 0.5


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    nullable = {**schema, "type": [schema["type"], "null"]}
    if "enum" in schema:
        nullable["enum"] = [*schema["enum"], None]
    return nullable


_TEXT = {"type": "string"}
_FIELD_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {**_TEXT, "description": "Plain-English field name the owner will see."},
        "kind": {
            "type": "string",
            "enum": list(FieldKind.__args__),
            "description": "money for amounts of currency; link for a value naming a record "
            "in another table.",
        },
        "source_column": _nullable(
            {**_TEXT, "description": "Exact column header this field is read from, or null."}
        ),
        "required": {"type": "boolean"},
        "unique": {"type": "boolean"},
        "role": _nullable({"type": "string", "enum": list(Role.__args__)}),
        "options": _nullable(
            {"type": "array", "items": _TEXT, "description": "Choices, for kind enum only."}
        ),
        "links_to": _nullable(
            {**_TEXT, "description": "For kind link: the label of the table it points to."}
        ),
        "link_sentence": _nullable(
            {**_TEXT, "description": "For kind link: e.g. 'Each sale belongs to one customer'."}
        ),
        "description": _nullable(_TEXT),
        "option_labels": _nullable(
            {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"value": _TEXT, "label": _TEXT},
                    "required": ["value", "label"],
                },
                "description": "For kind enum with coded values only: each code as written "
                "in the file and its plain label.",
            }
        ),
        "count_word": _nullable(
            {
                **_TEXT,
                "description": "Only for a number read from words in source_column: the word "
                "counted, e.g. 'large' where cells say '2 large 1 small'.",
            }
        ),
        "count_total_column": _nullable(
            {
                **_TEXT,
                "description": "With count_word: the column holding the row's whole quantity, "
                "used where a cell only says 'all large'.",
            }
        ),
        "worked_out": _nullable(
            {
                **_TEXT,
                "description": "Only when the value is worked out from other values: a "
                "spreadsheet formula written with column names in square brackets, e.g. "
                "=[Qty]*[Unit price], or =SUMIFS(Sales![Amount], Sales![Customer], [Name]).",
            }
        ),
    },
    # option_labels is required (null when there are none), so codes are never passed over.
    "required": [
        "label",
        "kind",
        "source_column",
        "required",
        "unique",
        "role",
        "option_labels",
    ],
}
PROPOSAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "abstain": {
            "type": "boolean",
            "description": "true if the description and files are not enough to design "
            "the tables with confidence.",
        },
        "abstain_reason": _nullable(_TEXT),
        "business_summary": {
            **_TEXT,
            "description": "One sentence: how you understood the business.",
        },
        "owner_requests": {
            "type": "array",
            "items": _TEXT,
            "description": "Each thing <owner_words> asks for or explains about the files, "
            "and how the design follows it; [] when there is none.",
        },
        "tables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {**_TEXT, "description": "Plural, e.g. 'Customers'."},
                    "description": _nullable(_TEXT),
                    "icon": _nullable({**_TEXT, "description": "A Lucide icon name."}),
                    "source_file": _nullable(_TEXT),
                    "source_sheet": _nullable(_TEXT),
                    "one_record_per": {
                        "type": "string",
                        "enum": ["row", "distinct_title"],
                        "description": "distinct_title when this table is split out of "
                        "another sheet (one record per distinct name).",
                    },
                    "fields": {"type": "array", "items": _FIELD_SCHEMA},
                    "skip_rows": _nullable(
                        {
                            "type": "array",
                            "items": {"type": "integer"},
                            "description": "Sheet row numbers that are not records.",
                        }
                    ),
                    "skip_reason": _nullable(_TEXT),
                    "starter_reports": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(StarterKey.__args__)},
                        "description": "Ready-made reports that fit this table; [] for none.",
                    },
                },
                "required": ["label", "source_file", "source_sheet", "one_record_per", "fields"],
            },
        },
        "assumptions": {"type": "array", "items": _TEXT},
        "left_out_sheets": {
            "type": "array",
            "items": _TEXT,
            "description": "Each sheet with rows that is not a table, as 'Sheet: why'.",
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": [
        "abstain",
        "business_summary",
        "owner_requests",
        "tables",
        "assumptions",
        "left_out_sheets",
        "confidence",
    ],
}


# --- Building the SSD -----------------------------------------------------------------------


@dataclass
class SourceSheet:
    file: str
    sheet: str
    headers: list[str]
    # Columns whose values repeat in the file, and columns filled on every row with no repeats.
    repeating: frozenset[str] = frozenset()
    distinct: frozenset[str] = frozenset()
    # Columns of numbers from -1 to 1 (a percent kept as a fraction).
    fractions: frozenset[str] = frozenset()
    # Spreadsheet formulas (ADR-32): header -> (formula text, the row it was written for),
    # and column letters -> header, so formulas can be read in column names.
    formulas: dict[str, tuple[str, int]] = field(default_factory=dict)
    # Formula columns whose formula differs from row to row (each row's value is worked out
    # from its own formula when the file is read, and the column stays typed in).
    varying: frozenset[str] = frozenset()
    letters: dict[str, str] = field(default_factory=dict)
    # The data rows (cells in header order), so proposed rules can be checked against them.
    rows: list[list[str]] = field(default_factory=list)
    row_numbers: list[int] = field(default_factory=list)
    # Set for a separate list found beside another sheet's main table: that sheet's name.
    part_of: str | None = None


@dataclass
class BuildResult:
    document: dict[str, Any]
    # Per table ID: how records are read from the source (spec: denormalized sheets).
    plan: dict[str, dict[str, Any]]
    # Lower-risk choices made automatically ("What we assumed").
    assumptions: list[dict[str, Any]] = field(default_factory=list)
    # Structural problems the owner must look at (design flags).
    flags: list[dict[str, Any]] = field(default_factory=list)


_TRANSFORMS = {
    "text": "trim",
    "integer": "parse_integer",
    "decimal": "parse_decimal",
    "money": "parse_money",
    "boolean": "parse_boolean",
    "date": "parse_date_day_first",
    "datetime": "parse_datetime",
    "enum": "enum_lookup",
    "link": "link_lookup",
}
_ICON_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


_IDENTIFIER_WORDS = frozenset(
    {
        *("id", "code", "tag", "no", "num", "number", "ref", "reference", "sku", "serial"),
        *("lot", "invoice", "receipt", "barcode", "account", "plate"),
        *("email", "e-mail", "phone", "mobile", "tel", "telephone"),
    }
)


_PERCENT_WORDS = frozenset({"pct", "percent", "percentage", "perc"})


def is_percent_column(column: str, source: SourceSheet) -> bool:
    """A column named as a percent (Defect_Rate_Pct, 'Margin %', Discount Percent) whose
    values are fractions (0.0133): shown as 1.33%. Any kind of business."""
    words = re.split(r"[\s._/()-]+|(?<=[a-z])(?=[A-Z])", column)
    named = "%" in column or any(w.casefold() in _PERCENT_WORDS for w in words if w)
    if not named and column in source.headers:
        # Or the values themselves were written as percents ("10%").
        i = source.headers.index(column)
        named = any(i < len(r) and str(r[i] or "").strip().endswith("%") for r in source.rows)
    return named and column in source.fractions


def looks_like_identifier(header: str | None) -> bool:
    """A column name that reads as an identifier: Asset_Tag, Order No, Customer Email."""
    words = re.split(r"[\s._/#-]+|(?<=[a-z])(?=[A-Z])", header or "")
    return any(w.casefold() in _IDENTIFIER_WORDS for w in words if w) or "#" in (header or "")


def _norm(text: str | None) -> str:
    return re.sub(r"[\s._-]+", " ", (text or "").casefold()).strip()


def singular(label: str) -> str:
    word = label.strip()
    lower = word.lower()
    if lower.endswith("ies") and len(word) > 3:
        return word[:-3] + "y"
    if lower.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if lower.endswith("s") and not lower.endswith("ss"):
        return word[:-1]
    return word


# Kinds of value that repeat by nature: never "different for every record" (ADR-06).
_NEVER_UNIQUE = frozenset({"date", "datetime", "money", "decimal", "boolean", "enum"})


class _Builder:
    def __init__(self, proposal: Proposal, sources: list[SourceSheet], currency: str):
        self.proposal = proposal
        self.sources = sources
        self.currency = currency
        self.assumptions: list[dict[str, Any]] = []
        self.flags: list[dict[str, Any]] = []
        # Rules the AI proposed for fields (ADR-32): (table, field, sheet, column, formula).
        self.ai_rules: list[tuple[str, str, str, str, str]] = []
        # The kinds counted in a column's words: (file, sheet, column) -> words.
        self._counted: dict[tuple[str, str, str], list[str]] = {}

    def _find_source(self, table: ProposedTable) -> SourceSheet | None:
        if table.source_file is None and table.source_sheet is None:
            return None
        matches = [
            s
            for s in self.sources
            if (table.source_file is None or _norm(s.file) == _norm(table.source_file))
            and (table.source_sheet is None or _norm(s.sheet) == _norm(table.source_sheet))
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches and table.source_file:
            by_file = [s for s in self.sources if _norm(s.file) == _norm(table.source_file)]
            if len(by_file) == 1:
                return by_file[0]
        if not matches and len(self.sources) == 1:
            return self.sources[0]
        self.flags.append(
            {
                "kind": "design",
                "table": table.label,
                "message": f"We couldn't tell which file '{table.label}' comes from, so it "
                "starts empty.",
            }
        )
        return None

    def _keep_every_row(self) -> None:
        """A sheet read only by tables of one record per distinct name loses the rows that
        differ: two branches of one company with different cities or brokers would become
        one record holding the first branch's values. When the rows sharing a name differ in
        any column the table reads, the table is split in two (ADR-35): one record per name
        holding the columns every row of that name agrees on (what other sheets link to by
        name), and one record per row ("<name> entries") holding the columns that differ,
        each linked to its name. Nothing in the file is lost, and a sale that names only the
        client links to the client, not to one of its rows. Listed under "What we assumed";
        nothing here knows any business words. The design prompt asks the AI to make this
        split itself, in the business's own words; this is the backstop when it doesn't
        (ADR-06: the backend validates)."""
        by_sheet: dict[int, list[int]] = {}
        sources = []
        for n, ptable in enumerate(self.proposal.tables):
            source = self._find_source_quietly(ptable)
            sources.append(source)
            if source is not None:
                by_sheet.setdefault(id(source), []).append(n)
        tables = list(self.proposal.tables)
        added: list[ProposedTable] = []
        labels = {_norm(t.label) for t in tables}
        for indexes in by_sheet.values():
            if any(tables[n].one_record_per == "row" for n in indexes):
                continue  # another table keeps every row (a sales sheet's Sales)
            for n in indexes:
                ptable, source = tables[n], sources[n]
                split = _split_by_name(ptable, source, labels)
                if split is None:
                    continue
                parent, entries, differing = split
                tables[n] = parent
                added.append(entries)
                labels.add(_norm(entries.label))
                self.assumptions.append(
                    {
                        "kind": "split_by_name",
                        "table": entries.label,
                        "message": f"Rows of {source.sheet} with the same name hold different "
                        f"{differing}, so each name is one of your {ptable.label.lower()} and "
                        f"each row is one of its {entries.label.lower()}. What every row of a "
                        f"name shares stays on {ptable.label}; what differs is on "
                        f"{entries.label}.",
                    }
                )
        self.proposal = self.proposal.model_copy(update={"tables": tables + added})

    def _read_counts(self) -> None:
        """Numbers written in words ("5 ripe 5 unripe", "all ripe"), in any business: each
        kind the column counts becomes a number field, read from the words by trusted code.
        The AI names the kinds (``count_word``); this checks its answer against the file, and
        adds the fields itself when the column plainly counts the same kinds again and again
        and the design missed it. The text stays in a field of its own, since it can say more
        ("jar. 2k deposit"). Listed under "What we assumed"."""
        tables = []
        for ptable in self.proposal.tables:
            source = self._find_source_quietly(ptable)
            tables.append(ptable if source is None else self._counts_of(ptable, source))
        self.proposal = self.proposal.model_copy(update={"tables": tables})

    def _counts_of(self, ptable: ProposedTable, source: SourceSheet) -> ProposedTable:
        headers = {_norm(h): h for h in source.headers}
        fields = list(ptable.fields)

        def column_of(f: ProposedField) -> str | None:
            return headers.get(_norm(f.source_column)) if f.source_column else None

        def is_number(column: str) -> bool:
            values = _column_values(source, column)
            read = [cells.parse_number(v).certainty != cells.Certainty.UNREADABLE for v in values]
            return bool(values) and sum(read) * 2 >= len(read)

        for column in source.headers:
            here = [f for f in fields if column_of(f) == column]
            if not here or is_number(column):
                # A real column of numbers, or one the table doesn't read.
                fields = [
                    f.model_copy(update={"count_word": None}) if f in here else f for f in fields
                ]
                continue
            values = _column_values(source, column)
            common = [] if ptable.one_record_per != "row" else kinds_in(values)

            def word_for(f: ProposedField, common=common) -> str | None:
                if f.kind not in ("integer", "decimal"):
                    return None
                # A number field on a column of words can only be a count of one of them.
                return f.count_word or next((k for k in common if same_kind(k, f.label)), None)

            asked = {id(f): w for f in here if (w := word_for(f))}
            kinds = list(dict.fromkeys(asked.values()))
            kinds += [k for k in common if not any(same_kind(k, w) for w in kinds)]
            said = [
                k
                for k in kinds
                if ptable.one_record_per == "row"
                and any(
                    any(same_kind(k, w) for w in counts(v) or {}) or only_kind(v, [k])
                    for v in values
                )
            ]
            dropped = [f for f in here if id(f) in asked and asked[id(f)] not in said]
            named = {_norm(f.label) for f in fields}
            missing = [
                k
                for k in common
                if len(common) >= 2
                and not any(same_kind(k, w) for w in asked.values())
                and _norm(k) not in named
            ]
            if not asked and not missing:
                continue
            total = next(
                (
                    c
                    for f in here
                    if id(f) in asked
                    and (c := headers.get(_norm(f.count_total_column)))
                    and is_number(c)
                ),
                None,
            ) or next(
                (
                    c
                    for f in fields
                    if f.role == "quantity" and (c := column_of(f)) and c != column and is_number(c)
                ),
                None,
            )
            whole = all(
                n == n.to_integral_value() for v in values for n in (counts(v) or {}).values()
            )
            plain = {"required": False, "unique": False, "role": None, "worked_out": None}
            plain |= {"count_total_column": total, "kind": "integer" if whole else "decimal"}
            out, labels = [], []
            for f in fields:
                if f in dropped:
                    continue
                if id(f) in asked:
                    f = f.model_copy(update={**plain, "count_word": asked[id(f)]})
                    labels.append(f.label)
                elif f in here and f.count_word:
                    f = f.model_copy(update={"count_word": None})  # not a number field
                out.append(f)
            for k in missing:
                label = k[:1].upper() + k[1:]
                out.append(ProposedField(label=label, source_column=column, count_word=k, **plain))
                labels.append(label)
            if not labels:
                fields = out
                continue
            if not any(column_of(f) == column and not f.count_word for f in out):
                label = column if _norm(column) not in {_norm(f.label) for f in out} else "Details"
                out.append(ProposedField(label=label, kind="text", source_column=column))
            self._counted[(source.file, source.sheet, _norm(column))] = said or kinds
            example = next((v for v in values if counts(v)), values[0])
            self.assumptions.append(
                {
                    "kind": "counts_in_words",
                    "table": ptable.label,
                    "field": labels[0],
                    "message": f"Read {' and '.join(labels)} as numbers from '{column}' (like "
                    f"“{cells.clean_text(example)[:60]}”)"
                    + (f", with '{total}' where it names only one" if total else "")
                    + ". Rows that don't say are left empty.",
                }
            )
            fields = out
        return ptable.model_copy(update={"fields": fields})

    def _count(self, pfield: ProposedField, source: SourceSheet) -> dict[str, Any] | None:
        """The read plan of a number counted in words, for its source mapping."""
        if not pfield.count_word:
            return None
        kinds = self._counted.get((source.file, source.sheet, _norm(pfield.source_column)))
        if not kinds:
            return None
        return {
            "word": pfield.count_word,
            "kinds": kinds,
            **({"total_column": pfield.count_total_column} if pfield.count_total_column else {}),
        }

    def _find_source_quietly(self, table: ProposedTable) -> SourceSheet | None:
        flags = list(self.flags)
        try:
            return self._find_source(table)
        finally:
            self.flags = flags

    def build(self) -> BuildResult:
        self._keep_every_row()
        self._read_counts()
        tables_doc: list[dict[str, Any]] = []
        plan: dict[str, dict[str, Any]] = {}
        table_keys: set[str] = set()
        by_label: dict[str, dict[str, Any]] = {}
        pending_links: list[tuple[dict[str, Any], dict[str, Any], ProposedField]] = []
        mappings: list[dict[str, Any]] = []

        for ptable in self.proposal.tables:
            if _norm(ptable.label) in by_label:
                self.flags.append(
                    {
                        "kind": "design",
                        "table": ptable.label,
                        "message": f"The design had two tables called '{ptable.label}'; "
                        "we kept the first.",
                    }
                )
                continue
            source = self._find_source(ptable)
            key = make_machine_key(ptable.label, table_keys)
            table_keys.add(key)
            icon = (ptable.icon or "").strip().lower()
            tdoc: dict[str, Any] = {
                "id": new_id("table"),
                "key": key,
                "label": ptable.label,
                "description": ptable.description,
                "icon": icon if _ICON_RE.fullmatch(icon) else None,
                "fields": [],
            }
            by_label[_norm(ptable.label)] = tdoc
            field_keys: set[str] = set()
            used_roles: set[str] = set()
            for pfield in ptable.fields:
                fdoc = self._field(ptable, pfield, source, field_keys, used_roles)
                if fdoc is None:
                    continue
                tdoc["fields"].append(fdoc)
                if pfield.kind == "link":
                    pending_links.append((tdoc, fdoc, pfield))
                column = fdoc.pop("_source_column", None)
                worked_out = fdoc.pop("_worked_out", None)
                if worked_out and source is not None:
                    self.ai_rules.append(
                        (tdoc["id"], fdoc["id"], source.sheet, column or fdoc["label"], worked_out)
                    )
                if column and source is not None:
                    mappings.append(
                        {
                            "id": new_id("mapping"),
                            "source_file": source.file,
                            "sheet": source.sheet,
                            "column": column,
                            "table": tdoc["id"],
                            "field": fdoc["id"],
                            "transform": _TRANSFORMS[pfield.kind],
                            **({"count": count} if (count := self._count(pfield, source)) else {}),
                        }
                    )
            if not tdoc["fields"]:
                self.flags.append(
                    {
                        "kind": "design",
                        "table": ptable.label,
                        "message": f"'{ptable.label}' had no usable fields, so we left it out.",
                    }
                )
                del by_label[_norm(ptable.label)]
                continue
            self._ensure_title(tdoc, ptable, source)
            if ptable.starter_reports is not None:
                tdoc["starters"] = list(dict.fromkeys(ptable.starter_reports))
            tables_doc_so_far = {"tables": [*tables_doc, tdoc]}
            if needs_record_number(tdoc):
                field = add_record_number(tables_doc_so_far, tdoc)
                if not any(f.get("display_role") == "title" for f in tdoc["fields"]):
                    # Nothing else names a record: its number does (PRE-001).
                    field["display_role"] = "title"
                self.assumptions.append(
                    {
                        "kind": "record_number",
                        "table": ptable.label,
                        "field": field["label"],
                        "message": f"Nothing in {ptable.label} is different for every record, "
                        f"so each gets a {field['label']} "
                        f"({field['generated']['prefix']}-001, "
                        f"{field['generated']['prefix']}-002, ...).",
                    }
                )
            mode = ptable.one_record_per
            if mode == "distinct_title" and not any(
                f.get("display_role") == "title" for f in tdoc["fields"]
            ):
                mode = "row"
            plan[tdoc["id"]] = {
                "one_record_per": mode,
                "source_file": source.file if source else None,
                "source_sheet": source.sheet if source else None,
            }
            skipped = self._skip_rows(
                ptable, source, [m["column"] for m in mappings if m["table"] == tdoc["id"]]
            )
            if skipped:
                plan[tdoc["id"]]["skip_rows"] = skipped
            tables_doc.append(tdoc)

        relationships = self._relationships(pending_links, by_label, tables_doc)
        self._mark_lines(relationships, tables_doc, plan, mappings)
        valid_fields = {f["id"] for t in tables_doc for f in t["fields"]}
        mappings = [m for m in mappings if m["field"] in valid_fields]
        document = {
            "spec_version": "1.0",
            "tables": tables_doc,
            "relationships": relationships,
            "source_mappings": mappings,
        }
        # The owner's own formulas become worked-out fields (ADR-32), before stock: a stock
        # column the file already works out keeps the file's rule.
        from .formula_rules import apply_formula_rules

        valid = {f["id"] for t in document["tables"] for f in t["fields"]}
        worked, kept, flags = apply_formula_rules(
            document,
            plan,
            self.sources,
            currency=self.currency,
            ai_rules=[r for r in self.ai_rules if r[1] in valid],
        )
        self.assumptions.extend(worked)
        self.assumptions.extend(kept)
        self.flags.extend(flags)
        # Stock on hand is worked out, never typed in (ADR-29).
        self.assumptions.extend(add_stock_tracking(document))
        return BuildResult(document, plan, self.assumptions, self.flags)

    def _unique(
        self,
        ptable: ProposedTable,
        pfield: ProposedField,
        source: SourceSheet | None,
        column: str | None,
    ) -> bool:
        """The AI's unique mark, checked against the owner's file (database integrity first).

        * An identifier-like column (code, tag, number, email, phone) keeps its unique rule
          even when values repeat: that is a data problem the owner decides at review.
        * A descriptive column (a place, category, role) whose values repeat is not unique;
          the AI was wrong and the rule is dropped, shown under "What we assumed".
        * An identifier-like column the AI left alone, filled on every row with no repeats,
          is made unique, also shown under "What we assumed"."""
        unique = bool(pfield.unique)
        if (
            not column
            or source is None
            or pfield.kind == "link"
            or ptable.one_record_per == "distinct_title"
        ):
            return unique
        identifier = looks_like_identifier(column) or looks_like_identifier(pfield.label)
        if unique and pfield.kind in _NEVER_UNIQUE and pfield.role != "title":
            # Dates, amounts, measures and choices repeat by nature: two trips can leave on
            # the same day even if no two in the file did.
            self.assumptions.append(
                {
                    "kind": "type_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Two {ptable.label.lower()} can have the same "
                    f"{pfield.label}, so it doesn't have to be different for each one.",
                }
            )
            return False
        if unique and column in source.repeating and not identifier:
            self.assumptions.append(
                {
                    "kind": "type_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Many {ptable.label.lower()} share the same {pfield.label}, "
                    "so it doesn't have to be different for each one.",
                }
            )
            return False
        if (
            not unique
            and identifier
            and column in source.distinct
            and pfield.kind in ("text", "integer")
        ):
            self.assumptions.append(
                {
                    "kind": "type_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Made {pfield.label} different for every record: it looks "
                    "like an identifier and no value repeats in your file.",
                }
            )
            return True
        return unique

    def _field(
        self,
        ptable: ProposedTable,
        pfield: ProposedField,
        source: SourceSheet | None,
        field_keys: set[str],
        used_roles: set[str],
    ) -> dict[str, Any] | None:
        kind = pfield.kind
        column = None
        if pfield.source_column and source is not None:
            column = next(
                (h for h in source.headers if _norm(h) == _norm(pfield.source_column)), None
            )
            if column is None:
                self.flags.append(
                    {
                        "kind": "design",
                        "table": ptable.label,
                        "field": pfield.label,
                        "message": f"'{pfield.label}' was meant to come from a column called "
                        f"'{pfield.source_column}', which isn't in {source.sheet}. "
                        "It starts empty.",
                    }
                )
        unique = self._unique(ptable, pfield, source, column)
        key = make_machine_key(pfield.label, field_keys)
        field_keys.add(key)
        fdoc: dict[str, Any] = {
            "id": new_id("field"),
            "key": key,
            "label": pfield.label,
            "description": pfield.description,
            "required": bool(pfield.required),
            "unique": unique,
            "provenance": {
                "origin": "ai",
                "source_file": source.file if (source and column) else None,
                "source_column": column,
            },
            "_source_column": column,
            "_worked_out": pfield.worked_out,
        }
        if column and _norm(column) != _norm(pfield.label) and not pfield.count_word:
            self.assumptions.append(
                {
                    "kind": "label_cleanup",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Called the column '{column}' “{pfield.label}”.",
                }
            )

        if kind == "enum" and not pfield.options:
            kind = "text"
            self.assumptions.append(
                {
                    "kind": "type_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Kept '{pfield.label}' as text because no choices were given.",
                }
            )
        labels: list[str] = []
        codes: list[OptionLabel] = []
        if kind == "enum":
            labels = list(pfield.options or [])
            if column and source is not None:
                values = _column_values(source, column)
                codes = plain_codes(labels, pfield.option_labels or [], values)
                # A plain label is what its code is shown as, never a second choice beside it.
                plain = {cells.normalize_key(c.label) for c in codes}
                labels = [o for o in labels if cells.normalize_key(o) not in plain]
            else:
                codes = list(pfield.option_labels or [])
            if column and source is not None:
                known = {cells.normalize_key(c.value) for c in codes}
                labels, added = complete_options(labels, values)
                # The file's own "Paid" beside its "p" reads in through the label.
                labels = [o for o in labels if cells.normalize_key(o) not in plain]
                added = [a for a in added if cells.normalize_key(a) not in known | plain]
                if len(labels) > MAX_ENUM_OPTIONS:
                    # Too many different values for a list of choices: it's free text.
                    labels = []
                    kind = "text"
                    self.assumptions.append(
                        {
                            "kind": "type_choice",
                            "table": ptable.label,
                            "field": pfield.label,
                            "field_id": fdoc["id"],
                            "undoable": False,
                            "message": f"Kept '{pfield.label}' as text: your file has more "
                            f"than {MAX_ENUM_OPTIONS} different values in '{column}'.",
                        }
                    )
                elif added:
                    shown = ", ".join(f"“{a}”" for a in added[:8])
                    more = f" and {len(added) - 8} more" if len(added) > 8 else ""
                    self.assumptions.append(
                        {
                            "kind": "options_from_file",
                            "table": ptable.label,
                            "field": pfield.label,
                            "message": f"Added {shown}{more} to the choices for "
                            f"{pfield.label}: they are in your file.",
                        }
                    )
        if kind == "money":
            fdoc.update(
                type="decimal",
                scale=MONEY_SCALE,
                precision=MONEY_PRECISION,
                currency=self.currency,
            )
        elif kind == "decimal":
            fdoc.update(type="decimal", scale=DECIMAL_SCALE, precision=DECIMAL_PRECISION)
            if column and source is not None and is_percent_column(column, source):
                fdoc["display_format"] = "percent"
        elif kind == "link":
            fdoc.update(type="reference", unique=False)
        elif kind == "enum":
            options, seen = [], set()
            for label in labels:
                okey = make_machine_key(label, seen)
                seen.add(okey)
                options.append({"key": okey, "label": label})
            self._label_codes(ptable, pfield, options, codes)
            fdoc.update(type="enum", options=options)
        else:
            fdoc["type"] = kind

        role = pfield.role
        if kind == "money":
            role = "money"
        fits = {
            "title": kind == "text",
            "money": kind == "money",
            "quantity": kind in ("integer", "decimal"),
            "status": kind == "enum",
            "date": kind in ("date", "datetime"),
        }
        if (
            role == "title"
            and ptable.one_record_per == "row"
            and column
            and source is not None
            and poor_name(_column_values(source, column))
        ):
            # Values that repeat across many rows (an order's details) or read as notes
            # don't tell one record from another (ADR-06: the backend checks the design).
            role = None
            self.assumptions.append(
                {
                    "kind": "title_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"Didn't use '{pfield.label}' as the name of each "
                    f"{singular(ptable.label).lower()}: most of its values repeat.",
                }
            )
        if role and fits.get(role) and (role in ("money", "quantity") or role not in used_roles):
            fdoc["display_role"] = role
            used_roles.add(role)
        elif kind in ("date", "datetime") and "date" not in used_roles:
            fdoc["display_role"] = "date"
            used_roles.add("date")

        if column and kind not in ("text", "link") and not pfield.count_word:
            self.assumptions.append(
                {
                    "kind": "type_choice",
                    "table": ptable.label,
                    "field": pfield.label,
                    "field_id": fdoc["id"],
                    "undoable": True,
                    "message": f"Read '{column}' as {_KIND_WORDS[kind]}.",
                }
            )
        return fdoc

    def _ensure_title(
        self, tdoc: dict[str, Any], ptable: ProposedTable, source: SourceSheet | None
    ) -> None:
        """A name for each record when the design gave none: the first text field filled on
        most rows whose values tell records apart, else (once record numbers are added) its
        record number."""
        if any(f.get("display_role") == "title" for f in tdoc["fields"]):
            return

        def usable(f: dict[str, Any]) -> bool:
            column = (f.get("provenance") or {}).get("source_column")
            if ptable.one_record_per != "row" or not column or source is None:
                return True
            if column not in source.headers:
                return False
            values = _column_values(source, column)
            # Filled on most rows, and mostly different: it can tell records apart.
            return len(values) >= 0.8 * len(source.rows) and not poor_name(values)

        first_text = next((f for f in tdoc["fields"] if f["type"] == "text" and usable(f)), None)
        if first_text is not None:
            first_text["display_role"] = "title"
            self.assumptions.append(
                {
                    "kind": "title_choice",
                    "table": ptable.label,
                    "field": first_text["label"],
                    "message": f"Used '{first_text['label']}' as the name of each "
                    f"{singular(ptable.label).lower()}.",
                }
            )

    def _label_codes(
        self,
        ptable: ProposedTable,
        pfield: ProposedField,
        options: list[dict[str, str]],
        codes: list[OptionLabel],
    ) -> None:
        """The AI's plain labels for coded choices ("p" shown as "Paid"), checked: each code
        must be one of the choices (so it is in the file or the design), keep reading in as
        written, and no two choices may end up with the same label."""
        if not codes:
            return
        by_value = {cells.normalize_key(o["label"]): o for o in options}
        taken = {cells.normalize_key(o["label"]) for o in options}
        done = []
        for item in codes:
            option = by_value.get(cells.normalize_key(item.value))
            label = cells.clean_text(item.label)
            if (
                option is None
                or not label
                or cells.normalize_key(label) == cells.normalize_key(option["label"])
            ):
                continue
            if cells.normalize_key(option["key"].replace("_", " ")) != cells.normalize_key(
                item.value
            ):
                continue  # the code wouldn't read in any more once relabelled
            if cells.normalize_key(label) in taken:
                continue
            taken.add(cells.normalize_key(label))
            done.append(f"“{option['label']}” as “{label}”")
            option["label"] = label
        if done:
            self.assumptions.append(
                {
                    "kind": "option_labels",
                    "table": ptable.label,
                    "field": pfield.label,
                    "message": f"In {pfield.label}, showing {', '.join(done[:8])}. Your "
                    "file's codes still read in as before.",
                }
            )

    def _skip_rows(
        self, ptable: ProposedTable, source: SourceSheet | None, columns: list[str]
    ) -> dict[str, str]:
        """Rows the AI says are not records, checked against the file: a row is set aside
        only when it is a data row of the sheet that leaves empty a column every other row
        fills (at least 90% of them), or has at most half the cells of a usual row. Anything
        else looks like a record and is kept. At most a tenth of the rows (two at least)."""
        if not ptable.skip_rows or source is None or not columns:
            return {}
        reason = cells.clean_text(ptable.skip_reason or "") or "it isn't a record"
        idx = [source.headers.index(c) for c in columns if c in source.headers]
        rows = dict(zip(source.row_numbers, source.rows, strict=False))

        def filled(row: list[str], i: int) -> bool:
            return i < len(row) and not cells.is_blank(row[i])

        steady = [i for i in idx if sum(filled(r, i) for r in source.rows) >= 0.9 * len(rows)]
        counts = sorted(sum(filled(r, i) for i in idx) for r in source.rows)
        usual = counts[len(counts) // 2] if counts else 0
        limit = max(2, len(rows) // 10)
        kept, skipped = [], {}
        for number in dict.fromkeys(ptable.skip_rows):
            row = rows.get(number)
            if row is None:
                continue
            unlike = any(not filled(row, i) for i in steady) or (
                sum(filled(row, i) for i in idx) * 2 <= usual
            )
            if unlike and len(skipped) < limit:
                skipped[str(number)] = reason
            else:
                kept.append(number)
        if kept:
            shown = ", ".join(str(n) for n in kept[:8])
            self.assumptions.append(
                {
                    "kind": "rows_kept",
                    "table": ptable.label,
                    "message": f"Kept row(s) {shown} of {source.sheet} in {ptable.label}: "
                    "they look like the other records.",
                }
            )
        return skipped

    def _mark_lines(self, relationships, tables_doc, plan, mappings) -> None:
        """Receipts and their items, in any business (ADR-31): a row table that links to a
        table split from the same sheet by an identifier (a receipt, order or invoice
        number), and also links somewhere else (the product), holds that record's lines.
        One receipt can then hold many products; its items are entered inside it and
        deleted with it."""
        tables = {t["id"]: t for t in tables_doc}
        column_of = {m["field"]: m["column"] for m in mappings}
        links_from: dict[str, int] = {}
        for rel in relationships:
            links_from[rel["from_table"]] = links_from.get(rel["from_table"], 0) + 1
        for rel in relationships:
            src, dst = plan.get(rel["from_table"], {}), plan.get(rel["to_table"], {})
            if src.get("one_record_per") != "row" or dst.get("one_record_per") != "distinct_title":
                continue
            if (src.get("source_file"), src.get("source_sheet")) != (
                dst.get("source_file"),
                dst.get("source_sheet"),
            ):
                continue
            title = next(
                (f for f in tables[rel["to_table"]]["fields"] if f.get("display_role") == "title"),
                None,
            )
            key_column = column_of.get(title["id"]) if title else None
            if not key_column or not looks_like_identifier(key_column):
                continue
            if links_from.get(rel["from_table"], 0) < 2:
                continue  # no product (or other) link: not a line
            rel.update(lines=True, optional=False, on_delete="cascade")
            # The receipt number names one receipt: unique, so no extra record number.
            parent = tables[rel["to_table"]]
            title["unique"] = True
            parent["fields"] = [f for f in parent["fields"] if not f.get("generated")]
            self.assumptions[:] = [
                a
                for a in self.assumptions
                if not (a.get("kind") == "record_number" and a.get("table") == parent["label"])
            ]
            source = tables[rel["from_table"]]
            for f in source["fields"]:
                if f["id"] == rel["from_field"]:
                    f["required"] = True
            self.assumptions.append(
                {
                    "kind": "lines",
                    "table": source["label"],
                    "message": f"Each {singular(tables[rel['to_table']]['label']).lower()} "
                    f"can hold many {source['label'].lower()}; they are added inside it.",
                }
            )

    def _relationships(self, pending, by_label, tables_doc) -> list[dict[str, Any]]:
        relationships: list[dict[str, Any]] = []
        for tdoc, fdoc, pfield in pending:
            target = by_label.get(_norm(pfield.links_to))
            if target is None or target is tdoc:
                # Keep the value as plain text instead of dropping the column.
                fdoc["type"] = "text"
                fdoc.pop("display_role", None)
                self.flags.append(
                    {
                        "kind": "design",
                        "table": tdoc["label"],
                        "field": fdoc["label"],
                        "message": f"'{fdoc['label']}' was meant to link to "
                        f"'{pfield.links_to}', which isn't one of the tables. We kept it as "
                        "text.",
                    }
                )
                continue
            sentence = pfield.link_sentence or (
                f"Each {singular(tdoc['label']).lower()} belongs to one "
                f"{singular(target['label']).lower()}"
            )
            relationships.append(
                {
                    "id": new_id("relationship"),
                    "from_table": tdoc["id"],
                    "from_field": fdoc["id"],
                    "to_table": target["id"],
                    "cardinality": "many_to_one",
                    "optional": not fdoc["required"],
                    "on_delete": "restrict",
                    "description": sentence[:120],
                }
            )
        return relationships


_KIND_WORDS = {
    "integer": "whole numbers",
    "decimal": "numbers",
    "money": "amounts of money",
    "boolean": "yes/no",
    "date": "dates",
    "datetime": "dates and times",
    "enum": "a fixed list of choices",
}


def _split_by_name(
    ptable: ProposedTable, source: SourceSheet | None, labels: set[str]
) -> tuple[ProposedTable, ProposedTable, str] | None:
    """The table of one record per name, and a table of one record per row linked to it,
    when rows sharing a name differ (ADR-35); None when every name's rows agree."""
    differing = _differing_fields(ptable, source)
    if not differing:
        return None
    title = next(f for f in ptable.fields if f.role == "title" and f.source_column)
    name = singular(ptable.label)
    label = f"{name} entries"
    n = 2
    while _norm(label) in labels:
        label = f"{name} entries {n}"
        n += 1
    keep = [f for f in ptable.fields if f.label not in differing]
    link = ProposedField(
        label=name,
        kind="link",
        source_column=title.source_column,
        required=True,
        links_to=ptable.label,
        link_sentence=f"Each of these rows belongs to one {name.lower()}.",
    )
    moved = [
        f.model_copy(update={"role": None if f.role == "title" else f.role})
        for f in ptable.fields
        if f.label in differing
    ]
    entries = ProposedTable(
        label=label,
        description=f"The rows of {source.sheet} for each {name.lower()}, with what "
        "differs between them.",
        icon=ptable.icon,
        source_file=ptable.source_file,
        source_sheet=ptable.source_sheet,
        one_record_per="row",
        fields=[link, *moved],
    )
    parent = ptable.model_copy(update={"fields": keep})
    return parent, entries, differing[0]


def _differing_fields(ptable: ProposedTable, source: SourceSheet | None) -> list[str]:
    """The fields (other than the name) whose values differ between rows sharing a name, a
    blank counting as a value. Empty when every name's rows agree."""
    if source is None or ptable.one_record_per != "distinct_title" or not source.rows:
        return []
    title = next((f for f in ptable.fields if f.role == "title" and f.source_column), None)
    if title is None or title.source_column not in source.headers:
        return []
    t = source.headers.index(title.source_column)
    out = []
    for f in ptable.fields:
        if f is title or not f.source_column or f.source_column not in source.headers:
            continue
        i = source.headers.index(f.source_column)
        seen: dict[str, str] = {}
        for row in source.rows:
            name = cells.normalize_key(cells.clean_text(row[t] if t < len(row) else ""))
            if not name:
                continue
            value = cells.clean_text(row[i] if i < len(row) else "").casefold()
            if seen.setdefault(name, value) != value:
                out.append(f.label)
                break
    return out


def missed_sheets(proposal: Proposal, sources: list[SourceSheet]) -> list[SourceSheet]:
    """Sheets of records no table reads and the design doesn't say it left out."""
    read = {(_norm(t.source_file), _norm(t.source_sheet)) for t in proposal.tables}
    read_sheets = {_norm(t.source_sheet) for t in proposal.tables if t.source_sheet}
    left_out = [_norm(text.split(":", 1)[0]) for text in proposal.left_out_sheets]
    out = []
    for s in sources:
        if len(s.rows) < 2 or len(s.headers) < 2:
            continue
        if (_norm(s.file), _norm(s.sheet)) in read or _norm(s.sheet) in read_sheets:
            continue
        if _norm(s.sheet) in left_out:
            continue
        out.append(s)
    return out


def build_ssd(proposal: Proposal, sources: list[SourceSheet], *, currency: str) -> BuildResult:
    return _Builder(proposal, sources, currency).build()


# --- Choice lists (enums) checked against the file ------------------------------------------

MAX_CODE_LENGTH = 3


def is_code(value: str) -> bool:
    """A value too short to say what it means on its own: "p", "un", "N/A"."""
    letters = [c for c in value if c.isalpha()]
    return 0 < len(letters) <= MAX_CODE_LENGTH and not any(c.isdigit() for c in value)


def plain_codes(
    options: list[str], option_labels: list[OptionLabel], values: list[str]
) -> list[OptionLabel]:
    """The plain label of each code the file uses. The AI pairs them (option_labels), either
    way round. When it only listed plain choices the file never uses ("Paid", "Unpaid") next
    to codes it left unexplained ("p", "un"), a code goes with the one choice it starts."""
    key = cells.normalize_key
    in_file = {key(v): cells.clean_text(v) for v in values}
    pairs: dict[str, OptionLabel] = {}
    for item in option_labels:
        value, label = key(item.value), key(item.label)
        if value not in in_file and label in in_file and len(label) < len(value):
            item = OptionLabel(value=item.label, label=item.value[:40])
            value, label = label, value
        if value != label:
            pairs.setdefault(value, item)
    taken = {key(p.label) for p in pairs.values()}
    unused = [o for o in options if key(o) not in in_file and key(o) not in taken]
    codes = [k for k, shown in in_file.items() if is_code(shown) and k not in pairs]
    starts = {c: [o for o in unused if key(o).startswith(c) and key(o) != c] for c in codes}
    for code, found in starts.items():
        rivals = [c for c in codes if c != code and found and found[0] in starts[c]]
        if len(found) == 1 and not rivals and len(found[0]) <= 40:
            pairs[code] = OptionLabel(value=in_file[code], label=found[0])
    return list(pairs.values())


def unexplained_codes(proposal: Proposal, sources: list[SourceSheet]) -> list[dict[str, Any]]:
    """Choice fields whose codes the design left without a plain label."""
    builder = _Builder(proposal, sources, "")
    out = []
    for table in proposal.tables:
        source = builder._find_source_quietly(table)
        if source is None:
            continue
        for f in table.fields:
            column = next((h for h in source.headers if _norm(h) == _norm(f.source_column)), None)
            if f.kind != "enum" or column is None:
                continue
            values = _column_values(source, column)
            done = {
                cells.normalize_key(c.value)
                for c in plain_codes(f.options or [], f.option_labels or [], values)
            }
            left = {
                cells.normalize_key(v): cells.clean_text(v)
                for v in values
                if is_code(cells.clean_text(v)) and cells.normalize_key(v) not in done
            }
            if left:
                out.append(
                    {
                        "table": table.label,
                        "field": f.label,
                        "column": column,
                        "codes": sorted(left.values())[:MAX_ENUM_OPTIONS],
                        "choices": list(f.options or []),
                    }
                )
    return out


def with_code_labels(proposal: Proposal, answers: list["CodeLabel"]) -> Proposal:
    """The design with the plain labels the AI gave when asked again about its codes."""
    by_field: dict[tuple[str, str], list[OptionLabel]] = {}
    for a in answers:
        if a.label and a.value:
            by_field.setdefault((_norm(a.table), _norm(a.field)), []).append(
                OptionLabel(value=a.value, label=a.label)
            )
    tables = [
        t.model_copy(
            update={
                "fields": [
                    f.model_copy(update={"option_labels": [*(f.option_labels or []), *extra]})
                    if (extra := by_field.get((_norm(t.label), _norm(f.label))))
                    else f
                    for f in t.fields
                ]
            }
        )
        for t in proposal.tables
    ]
    return proposal.model_copy(update={"tables": tables})


class CodeLabel(_Lenient):
    table: ShortText
    field: ShortText
    value: ShortText
    # Empty when nothing the owner said or wrote makes the code's meaning clear.
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""


class CodeLabels(_Lenient):
    codes: Annotated[list[CodeLabel], Field(max_length=300)] = []


CODES_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "codes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"table": _TEXT, "field": _TEXT, "value": _TEXT, "label": _TEXT},
                "required": ["table", "field", "value", "label"],
            },
        }
    },
    "required": ["codes"],
}

_LOOSE = re.compile(r"[^a-z0-9]+")


def poor_name(values: list[str]) -> bool:
    """Values that can't name records one by one: most of them repeat (an order's details,
    a category, a status). Any kind of business."""
    if len(values) < 5:
        return False
    return len({cells.normalize_key(v) for v in values}) * 2 < len(values)


def _column_values(source: SourceSheet, column: str) -> list[str]:
    i = source.headers.index(column)
    return [row[i] for row in source.rows if i < len(row) and not cells.is_blank(row[i])]


def _loose(text: str) -> str:
    """Compared loosely: case, spaces and punctuation ignored, '&' read as 'and'."""
    return _LOOSE.sub("", cells.clean_text(text).casefold().replace("&", "and"))


def complete_options(labels: list[str], values: list[str]) -> tuple[list[str], list[str]]:
    """Every distinct value in the file becomes a choice, so real values are never asked
    about. Only a value that looks like a slip of another (a different spelling of a choice,
    or a rare near-copy of a more common value) is left out, for the owner to decide at
    review. Returns (all choices, the ones added)."""

    def key(text: str) -> str:
        return cells.normalize_key(text)

    known = {key(label) for label in labels}
    counts: dict[str, int] = {}
    shown: dict[str, str] = {}
    for raw in values:
        k = key(raw)
        counts[k] = counts.get(k, 0) + 1
        shown.setdefault(k, cells.clean_text(raw))
    added: list[str] = []
    # Most common first, so a rare near-copy is measured against the common spelling.
    for k in sorted(counts, key=lambda x: (-counts[x], x)):
        if k in known:
            continue
        loose = _loose(shown[k])
        others = [label for label in labels] + added
        if any(_loose(o) == loose for o in others):
            continue  # "Home and Office" next to "Home & Office": the owner decides
        if counts[k] <= 2 and any(
            _slip(loose, _loose(o)) and counts.get(key(o), 3) > counts[k] for o in others
        ):
            continue  # a rare near-copy of a more common value: likely a typo
        added.append(shown[k])
        known.add(k)
    return labels + added, added


def _slip(a: str, b: str) -> bool:
    """A typing slip: one letter added, left out, changed or two swapped."""
    import difflib

    if not a or not b or abs(len(a) - len(b)) > 1:
        return False
    if sorted(a) == sorted(b):
        return sum(x != y for x, y in zip(a, b, strict=False)) <= 2
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85 and min(len(a), len(b)) >= 4
