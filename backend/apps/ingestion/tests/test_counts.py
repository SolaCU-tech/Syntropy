"""Counts written in words, read for any kind of business."""

from decimal import Decimal

import pytest

from apps.ingestion.counts import count_of, counts, kinds_in


def test_only_text_that_is_nothing_but_counts_is_read():
    assert counts("5 ripe 5 unripe") == {"ripe": 5, "unripe": 5}
    assert counts("2 large and 1 small") == {"large": 2, "small": 1}
    for text in ("all ripe", "jar. 6800", "paid 7k each", "2 ripe 2 ripe"):
        assert counts(text) is None


@pytest.mark.parametrize(
    ("text", "total", "large", "small"),
    [
        ("2 large 1 small", 3, 2, 1),
        ("large", 4, 4, 0),
        ("All Large", 4, 4, 0),
        ("only small", 2, 0, 2),
        ("3 large", 3, 3, 0),
        ("3 large", 5, 3, None),  # the other two aren't said
        ("3 large", None, 3, None),
        ("large", None, None, None),  # how many isn't known
        ("half large", 4, None, None),
        ("not large", 4, None, None),
        ("large. 2k deposit", 4, None, None),
        ("2 large 1 medium", 3, 2, None),
        ("large small", 4, None, None),
        ("jar", 1, None, None),
        ("", 1, None, None),
    ],
)
def test_how_many_of_each_kind_a_text_says(text, total, large, small):
    total = None if total is None else Decimal(total)
    kinds = ["large", "small"]
    assert count_of(text, "large", kinds, total) == large
    assert count_of(text, "small", kinds, total) == small


def test_kinds_keep_coming_back():
    assert kinds_in(["2 Boxes 1 bag", "1 Boxes 1 bag", "3 Boxes, 2 bag", "1 crate"]) == [
        "Boxes",
        "bag",
    ]
    assert count_of("1 box", "Boxes", ["Boxes", "bag"], Decimal(1)) == 1
