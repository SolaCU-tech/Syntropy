"""Counts written in words ("5 ripe 5 unripe", "2 large, 1 small", "all ripe").

One text column often says how a quantity divides among a few kinds of thing. These
functions read such text for any business: the kinds come from the design or from the
values themselves, never from a word list here. Text that doesn't clearly say a number for
a kind gives nothing, so the owner fills it in instead of us guessing.
"""

import re
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal

COUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:x\s+)?([A-Za-z][A-Za-z-]{1,24})")
COUNT_GLUE = re.compile(r"^(?:\s|,|&|\+|/|;|\band\b)*$", re.IGNORECASE)
# Words that leave "ripe" meaning the whole quantity ("all ripe", "only ripe").
_WHOLE = frozenset({"all", "only", "just", "every", "everything", "both", "are", "is"})
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")

MIN_COUNTS = 3  # values a counted word needs (the pattern is narrow, so few are enough)
MAX_KINDS = 4


def counts(text: str) -> dict[str, Decimal] | None:
    """{word: number} when the whole text is counts of things ("5 ripe 5 unripe", "2 large,
    1 small"), else None. A word written twice is never guessed at."""
    found: dict[str, Decimal] = {}
    end = 0
    for m in COUNT.finditer(text):
        if not COUNT_GLUE.match(text[end : m.start()]):
            return None
        word = m.group(2).casefold()
        if word in found:
            return None
        found[word] = Decimal(m.group(1))
        end = m.end()
    if not found or not COUNT_GLUE.match(text[end:]):
        return None
    return found


def same_kind(a: str, b: str) -> bool:
    """The same word, in the singular or plural ("box", "boxes")."""
    a, b = a.casefold().strip(), b.casefold().strip()
    short, long = sorted((a, b), key=len)
    return a == b or long in (short + "s", short + "es")


def only_kind(text: str, kinds: Iterable[str]) -> str | None:
    """The one kind the text names as the whole of it: "ripe", "all ripe". Anything else in
    the text ("ripe, 2k deposit", "half ripe", "not ripe") gives None."""
    if any(c.isdigit() for c in text):
        return None
    words = [w for w in _WORD.findall(text.casefold()) if w not in _WHOLE]
    if len(words) != 1:
        return None
    return next((k for k in kinds if same_kind(k, words[0])), None)


def count_of(text: str, word: str, kinds: list[str], total: Decimal | None) -> Decimal | None:
    """How many of ``word`` the text says there are, or None when it doesn't say.

    A kind the text leaves out is 0 once the text accounts for the whole quantity: "ripe"
    on a quantity of 4 is 4 ripe and 0 unripe. ``total`` is the row's quantity, if known."""
    found = counts(text)
    if found is not None:
        for name, number in found.items():
            if same_kind(name, word):
                return number
        known = all(any(same_kind(name, k) for k in kinds) for name in found)
        if known and total is not None and sum(found.values()) == total:
            return Decimal(0)
        return None
    kind = only_kind(text, kinds)
    if kind is None or total is None:
        return None
    return total if same_kind(kind, word) else Decimal(0)


def kinds_in(values: Iterable[str]) -> list[str]:
    """The kinds a column keeps counting, most used first and spelled as in the file."""
    seen: Counter[str] = Counter()
    spelled: dict[str, Counter[str]] = {}
    for text in values:
        for word in counts(text) or {}:
            seen[word] += 1
        if counts(text):
            for m in COUNT.finditer(text):
                spelled.setdefault(m.group(2).casefold(), Counter())[m.group(2)] += 1
    return [
        spelled[word].most_common(1)[0][0]
        for word, n in sorted(seen.items(), key=lambda kv: -kv[1])
        if n >= MIN_COUNTS
    ][:MAX_KINDS]
