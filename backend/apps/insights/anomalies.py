"""Unusual days (spec section 10, Phase 7): a day whose total is far from normal.

Code finds the candidates and every number. Each of the last ``RECENT_DAYS`` finished days is
compared with the same weekday over the previous twelve weeks (or with every day, when the
business has too few of that weekday), using the median and the median absolute deviation,
so one earlier spike doesn't hide the next. A day is a candidate when it is at least
``THRESHOLD`` deviations out *and* far from the usual in plain terms (``HIGH``/``LOW``).

For each candidate, code also gathers what was different about the day: the biggest single
record's share, how many records there were against the usual, and which customer, product
or choice (a status, a payment method) made up much more of the day than it usually does.

The AI then judges the candidates in one call (ANOMALY_AI): whether each is worth the owner's
attention, and why, as a sentence with {placeholders} that code fills with the computed
numbers and names (ADR-23). The AI sees field and choice labels, ratios and shares, never
record values or names (docs/data-governance.md). Its sentence is used only if it keeps to
the placeholders it was given and writes no digits; otherwise code's own sentence is used.
Judgements are kept (AnomalyReview), so a day is asked about once, not every night.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from pydantic import BaseModel, Field

from apps.reports.services import Window
from apps.reports.starters import EXPENSE_WORDS, _date, _links, _money, done_condition, fits
from apps.reports.starters import sales_table as find_sales_table
from apps.schema_registry.ssd import FieldDef, LogicalType, Table

from . import text

logger = logging.getLogger("syntropy.insights")

RECENT_DAYS = 7  # finished days looked at each night
LOOKBACK_WEEKS = 12
MIN_WEEKDAY_SAMPLES = 6  # fewer than this: compare with every day instead
MIN_ACTIVE_SHARE = 0.7  # the baseline needs records on most of its days: a business that
# records a few times a week has no "usual day" to compare with
THRESHOLD = 3.5  # robust deviations above the usual
LOW_THRESHOLD = 2.5  # ...below it: a total can't fall further than to nothing
ALWAYS_ACTIVE = 0.9  # a day with no records at all, when 90% of the usual days have some
HIGH = Decimal("1.8")  # at least 80% above the usual...
LOW = Decimal("0.35")  # ...or at least 65% below it
MAX_CANDIDATES = 5
MAX_CHOICES = 12  # choice fields with more options than this aren't compared
BIG_SHARE = Decimal(40)  # % of the day a single record or group must reach to be evidence
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass
class Series:
    table: Table
    money: FieldDef
    when: FieldDef
    done: dict[str, Any] | None
    totals: dict[date, Decimal]
    counts: dict[date, int]


@dataclass
class Candidate:
    series: Series
    day: date
    total: Decimal
    typical: Decimal
    count: int
    typical_count: int
    baseline: str  # "weekday" or "all days"
    high: bool
    numbers: dict[str, dict[str, Any]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)  # what the AI sees

    @property
    def key(self) -> str:
        way = "up" if self.high else "down"
        return f"unusual_day:{self.series.table.id}:{self.day.isoformat()}:{way}"

    @property
    def fingerprint(self) -> str:
        raw = f"{self.total}:{self.count}:{self.typical}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


def money_tables(ssd) -> list[tuple[Table, FieldDef, FieldDef, dict[str, Any] | None]]:
    """The dated money tables worth watching: sales, and expenses when there are any."""
    out = []
    sales = find_sales_table(ssd)
    if sales is not None:
        out.append((sales, _money(sales), _date(sales), done_condition(sales)))
    for t in ssd.tables:
        if t is sales or not EXPENSE_WORDS.search(t.key) or not fits(t, "expenses"):
            continue
        money, when = _money(t), _date(t)
        if money is not None and when is not None:
            out.append((t, money, when, None))
            break
    return [o for o in out if o[1] is not None and o[2] is not None]


def _day(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def daily(ctx, table: Table, money: FieldDef, when: FieldDef, done, start: date, end: date):
    query: dict[str, Any] = {
        "table": table.id,
        "group_by": [{"field": when.id, "bucket": "day"}],
        "measures": [{"agg": "sum", "field": money.id}, {"agg": "count"}],
        "limit": 1000,
    }
    if done:
        query["where"] = {"all": [done]}
    _, result = ctx.run(query, Window("daily", start, end), on=when)
    totals: dict[date, Decimal] = {}
    counts: dict[date, int] = {}
    for row in result.rows:
        d = _day(row.get("g0"))
        if d is not None:
            totals[d] = text.decimal(row.get("m0"))
            counts[d] = int(row.get("m1") or 0)
    return totals, counts


def _robust(values: list[Decimal]) -> tuple[Decimal, Decimal]:
    med = Decimal(str(statistics.median(values)))
    mad = Decimal(str(statistics.median([abs(v - med) for v in values])))
    # A flat history (MAD 0) still allows ordinary wobble of a tenth of the usual.
    return med, max(mad * Decimal("1.4826"), med * Decimal("0.1"))


def baseline(s: Series, day: date) -> tuple[list[date], str] | None:
    start = day - timedelta(weeks=LOOKBACK_WEEKS)
    every = [start + timedelta(days=i) for i in range((day - start).days)]
    same = [d for d in every if d.weekday() == day.weekday()]
    for days, name in ((same, "weekday"), (every, "all days")):
        if name == "weekday" and len(same) < MIN_WEEKDAY_SAMPLES:
            continue
        active = sum(1 for d in days if s.totals.get(d, 0) > 0)
        if active >= len(days) * MIN_ACTIVE_SHARE:
            return days, name
    return None


def unusual(s: Series, day: date) -> Candidate | None:
    found = baseline(s, day)
    if found is None:
        return None
    days, name = found
    values = [s.totals.get(d, Decimal(0)) for d in days]
    med, scale = _robust(values)
    if med <= 0:
        return None
    total = s.totals.get(day, Decimal(0))
    z = (total - med) / scale
    ratio = total / med
    active = sum(1 for d in days if s.counts.get(d, 0) > 0) / len(days)
    empty = s.counts.get(day, 0) == 0 and active >= ALWAYS_ACTIVE
    if not ((z >= THRESHOLD and ratio >= HIGH) or (z <= -LOW_THRESHOLD and ratio <= LOW) or empty):
        return None
    typical_count = int(statistics.median([s.counts.get(d, 0) for d in days]))
    return Candidate(
        s, day, total, med, s.counts.get(day, 0), typical_count, name, high=total > med
    )


def candidates(ctx, *, days: list[date] | None = None) -> list[Candidate]:
    """Unusual days among ``days`` (default: the last RECENT_DAYS finished days)."""
    if days is None:
        days = [ctx.today - timedelta(days=i) for i in range(1, RECENT_DAYS + 1)]
    if not days:
        return []
    found = []
    for table, money, when, done in money_tables(ctx.ssd):
        start = min(days) - timedelta(weeks=LOOKBACK_WEEKS)
        totals, counts = daily(ctx, table, money, when, done, start, max(days) + timedelta(1))
        if not totals:
            continue
        s = Series(table, money, when, done, totals, counts)
        for d in sorted(days, reverse=True):
            c = unusual(s, d)
            if c is not None:
                found.append(c)
    found.sort(key=lambda c: abs(c.total - c.typical) / c.typical, reverse=True)
    return found[:MAX_CANDIDATES]


# --- What was different about the day ---------------------------------------------------


def _day_filter(c: Candidate) -> list[dict[str, Any]]:
    out = [
        {"field": c.series.when.id, "op": "gte", "value": c.day.isoformat()},
        {"field": c.series.when.id, "op": "lt", "value": (c.day + timedelta(1)).isoformat()},
    ]
    return out + ([c.series.done] if c.series.done else [])


def _share(part: Decimal, whole: Decimal) -> Decimal:
    return part / whole * 100 if whole > 0 else Decimal(0)


def _similar_days(c: Candidate) -> list[date]:
    """Earlier days in the lookback that were also far from the usual, the same way."""
    start = c.day - timedelta(weeks=LOOKBACK_WEEKS)
    out = []
    for d, total in c.series.totals.items():
        if not start <= d < c.day:
            continue
        if (c.high and total >= c.typical * HIGH) or (not c.high and total <= c.typical * LOW):
            out.append(d)
    if not c.high:  # days with nothing recorded aren't in the totals
        every = [start + timedelta(days=i) for i in range((c.day - start).days)]
        out += [d for d in every if d not in c.series.totals and d.weekday() == c.day.weekday()]
    return sorted(out)


def _month_length(d: date) -> int:
    return ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day


def gather(ctx, c: Candidate) -> None:
    """Fill the candidate's numbers, names and the evidence the AI judges."""
    s = c.series
    cur = s.money.currency
    weekday = WEEKDAYS[c.day.weekday()]
    c.numbers = {
        "total": text.money(c.total, cur),
        "typical": text.money(c.typical, cur),
        "count": text.count(c.count),
        "typical_count": text.count(c.typical_count),
    }
    c.names = {"day": f"{weekday} {c.day.day} {c.day:%b}", "weekday": weekday}
    c.evidence = [
        {
            "id": "records",
            "says": f"{c.count} records that day; usually {c.typical_count}",
            "placeholders": ["count", "typical_count"],
        },
        {
            "id": "calendar",
            "says": f"a {weekday}, day {c.day.day} of a {_month_length(c.day)}-day month",
            "placeholders": ["weekday"],
        },
    ]
    similar = _similar_days(c)
    if similar:
        c.numbers["similar_days"] = text.count(len(similar))
        month_end = all(_month_length(d) - d.day < 2 for d in similar) and (
            _month_length(c.day) - c.day.day < 2
        )
        same_date = len({d.day for d in similar} | {c.day.day}) == 1
        pattern = (
            ", all at the end of a month like this one"
            if month_end
            else f", all on day {c.day.day} of the month like this one"
            if same_date
            else ""
        )
        c.evidence.append(
            {
                "id": "similar",
                "says": f"{len(similar)} earlier days in the previous {LOOKBACK_WEEKS} weeks were "
                f"also {'at least 80% above' if c.high else 'at least 65% below'} the usual"
                + pattern,
                "placeholders": ["similar_days"],
            }
        )
    if c.total <= 0:
        return
    where = {"all": _day_filter(c)}
    _, top = ctx.run(
        {
            "table": s.table.id,
            "where": where,
            "select": [{"field": s.money.id}],
            "order_by": [{"by": "s0", "dir": "desc"}],
            "limit": 1,
        }
    )
    if top.rows:
        biggest = text.decimal(top.rows[0].get("s0"))
        share = _share(biggest, c.total)
        if share >= BIG_SHARE:
            c.numbers["biggest"] = text.money(biggest, cur)
            c.numbers["biggest_share"] = text.percent(share)
            c.evidence.append(
                {
                    "id": "biggest",
                    "says": f"the largest single record was {share:.0f}% of the day's total",
                    "placeholders": ["biggest", "biggest_share"],
                }
            )
    start = c.day - timedelta(weeks=LOOKBACK_WEEKS)
    groups: list[tuple[FieldDef, str]] = [(f, "link") for f, _ in _links(ctx.ssd, s.table)]
    groups += [
        (f, "choice")
        for f in s.table.fields
        if f.type == LogicalType.ENUM and f.options and len(f.options) <= MAX_CHOICES
    ]
    for n, (f, kind) in enumerate(groups):
        _, day_groups = ctx.run(
            {
                "table": s.table.id,
                "where": where,
                "group_by": [{"field": f.id}],
                "measures": [{"agg": "sum", "field": s.money.id}],
                "order_by": [{"by": "m0", "dir": "desc"}],
                "limit": 1,
            }
        )
        if not day_groups.rows or day_groups.rows[0].get("g0") in (None, ""):
            continue
        value = day_groups.rows[0]["g0"]
        part = text.decimal(day_groups.rows[0].get("m0"))
        share = _share(part, c.total)
        if share < BIG_SHARE:
            continue
        match = value["id"] if isinstance(value, dict) else value
        usual_where: list[dict[str, Any]] = [{"field": f.id, "op": "eq", "value": match}]
        if s.done:
            usual_where.append(s.done)
        total_q: dict[str, Any] = {
            "table": s.table.id,
            "measures": [{"agg": "sum", "field": s.money.id}],
        }
        if s.done:
            total_q["where"] = {"all": [s.done]}
        window = Window("usual", start, c.day)
        _, usual_part = ctx.run({**total_q, "where": {"all": usual_where}}, window, on=s.when)
        _, usual_total = ctx.run(total_q, window, on=s.when)
        usual = _share(
            text.decimal(usual_part.rows[0].get("m0")) if usual_part.rows else Decimal(0),
            text.decimal(usual_total.rows[0].get("m0")) if usual_total.rows else Decimal(0),
        )
        if share < usual * 2 and share - usual < 25:
            continue  # it is about as big a part of the day as usual
        slot = f"g{n}"
        if kind == "link":
            c.names[f"{slot}_name"] = (value.get("title") if isinstance(value, dict) else None) or (
                "Untitled"
            )
            what = f"one {f.label} (shown as {{{slot}_name}})"
        else:
            option = next((o for o in f.options if o.key == value), None)
            label = option.label if option else str(value)
            c.names[f"{slot}_name"] = label
            what = f"{f.label} = {label}"
        c.numbers[f"{slot}_share"] = text.percent(share)
        c.numbers[f"{slot}_usual"] = text.percent(usual)
        c.evidence.append(
            {
                "id": slot,
                "says": f"{what} made up {share:.0f}% of the day; usually {usual:.0f}% of "
                f"{s.table.label.lower()}",
                "placeholders": [f"{slot}_name", f"{slot}_share", f"{slot}_usual"],
            }
        )


def fallback_sentence(c: Candidate) -> str:
    noun = c.series.table.label.lower()
    if not c.high:
        if c.count == 0:
            return (
                f"No {noun} were recorded on {{day}}; a usual {{weekday}} brings {{typical}}. "
                "Were they entered?"
            )
        return (
            f"{c.series.table.label} on {{day}} came to {{total}}, well below the usual "
            "{typical}."
        )
    sentence = f"{c.series.table.label} on {{day}} came to {{total}}, against a usual {{typical}}."
    if "biggest" in c.numbers:
        sentence += " One record alone was {biggest} ({biggest_share} of the day)."
    return sentence


# --- The AI's judgement -------------------------------------------------------------------


class DayJudgement(BaseModel):
    id: str
    show: bool
    sentence: str = Field(max_length=400)


class Judgements(BaseModel):
    days: list[DayJudgement]


SYSTEM = (
    "You review unusual days found in a small business's records. For each day decide if "
    "the owner should look at it (show=true) or if it is ordinary for this kind of business "
    "and the evidence explains it harmlessly (show=false), for example a regular month-end "
    "bulk order. A missing day of records, a single very large record, or one customer or "
    "status making up an unusual share are usually worth showing. Then write one plain "
    "sentence (at most 40 words) saying what happened and the likely reason, using only the "
    "{placeholders} listed for that day, each at most once, and no digits of your own. "
    "Always include {day}."
)

PLACEHOLDER = re.compile(r"\{(\w+)\}")


def acceptable(sentence: str, allowed: set[str]) -> bool:
    used = PLACEHOLDER.findall(sentence)
    if "day" not in used or len(set(used)) != len(used) or not set(used) <= allowed:
        return False
    rest = PLACEHOLDER.sub("", sentence)
    return not re.search(r"\d", rest) and "{" not in rest and "}" not in rest


def _prompt(cands: list[Candidate], business: str) -> str:
    days = []
    for c in cands:
        allowed = ["day", "weekday", "total", "typical"] + [
            p for e in c.evidence for p in e["placeholders"]
        ]
        days.append(
            {
                "id": c.key,
                "table": c.series.table.label,
                "amount": c.series.money.label,
                "direction": "higher" if c.high else "lower",
                "times_usual": f"{c.total / c.typical:.1f}",
                "compared_with": "the same weekday over the previous 12 weeks"
                if c.baseline == "weekday"
                else "every day over the previous 12 weeks",
                "evidence": [e["says"] for e in c.evidence],
                "placeholders": sorted(set(allowed)),
            }
        )
    return json.dumps({"business": business, "days": days})


def _business(workspace) -> str:
    """The kind of business, as the owner described it in onboarding."""
    from apps.ingestion.models import BusinessProfile

    profile = BusinessProfile.objects.filter(workspace=workspace).first()
    if profile is None:
        return "a small business"
    return " ".join(p for p in (profile.business_type, profile.description) if p) or (
        "a small business"
    )


def judge(workspace, cands: list[Candidate]) -> dict[str, tuple[bool, str, bool]]:
    """{candidate key: (show, sentence template, by AI)}, reusing earlier judgements."""
    from apps.ai.client import UsageSink, ask_json
    from apps.ai.providers import JsonRequest, ProviderError

    from .models import AnomalyReview

    out: dict[str, tuple[bool, str, bool]] = {}
    known = {
        r.key: r
        for r in AnomalyReview.objects.filter(workspace=workspace, key__in=[c.key for c in cands])
    }
    ask = []
    for c in cands:
        r = known.get(c.key)
        if r is not None and r.fingerprint == c.fingerprint:
            out[c.key] = (r.show, r.sentence or fallback_sentence(c), bool(r.sentence))
        else:
            ask.append(c)
    if not ask:
        return out
    for c in ask:
        out[c.key] = (True, fallback_sentence(c), False)
    if not settings.ANOMALY_AI:
        return out
    business = _business(workspace)
    request = JsonRequest(
        purpose="anomaly_review",
        system=SYSTEM,
        prompt=_prompt(ask, business[:500]),
        schema=Judgements.model_json_schema(),
        max_output_tokens=1200,
        temperature=0.2,
    )
    try:
        answer = ask_json(request, Judgements, UsageSink(workspace=workspace))
    except ProviderError as exc:
        # Shown with code's own sentence; asked again tomorrow.
        logger.info("Unusual-day review skipped", extra={"error_code": exc.code})
        return out
    by_key = {c.key: c for c in ask}
    for j in answer.days:
        c = by_key.get(j.id)
        if c is None:
            continue
        allowed = {"day", "weekday", "total", "typical", *c.numbers, *c.names}
        ok = acceptable(j.sentence, allowed)
        if not ok:
            logger.info("Unusual-day sentence rejected by the number check")
        out[c.key] = (j.show, j.sentence if ok else fallback_sentence(c), ok)
        AnomalyReview.objects.update_or_create(
            workspace=workspace,
            key=c.key,
            defaults={
                "fingerprint": c.fingerprint,
                "show": j.show,
                "sentence": j.sentence if ok else "",
            },
        )
    return out
