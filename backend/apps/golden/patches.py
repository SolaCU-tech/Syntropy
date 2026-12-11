"""The special cases ADR-34 phase 7 may retire, and a switch to run without them.

Each entry is code written for one workbook pattern before the general mechanisms existed
(investigation, reconciliation, explained mismatches). ``patches_off()`` switches them off so
the scorecard can show whether the general mechanisms now cover each one, first replayed and
then with the live AI (``run_golden --patches-off``). A special case is removed only when the
cases that needed it pass without it, live.

Kept on purpose, not listed: checks of the AI's answer against the file (every distinct
value becomes a choice, unique marks checked against repeats), which are the backend
validating the AI (ADR-06), not patches for one workbook.
"""

from __future__ import annotations

import re
from contextlib import ExitStack, contextmanager
from unittest import mock

PATCHES = {
    "rule_exception": (
        "One shared value explains the rows an AI rule misses (PR 38, "
        "formula_rules._with_exception); covered by phase 6 explanations"
    ),
    "undone_words": (
        "Status words that mean a movement didn't happen (stock._UNDONE: cancel, return, "
        "void...); reconciliation now asks instead of a silent wrong stock"
    ),
}


@contextmanager
def patches_off():
    import apps.ai.formula_rules as formula_rules
    import apps.schema_registry.stock as stock

    with ExitStack() as stack:
        stack.enter_context(
            mock.patch.object(formula_rules, "_with_exception", lambda *a, **k: None)
        )
        stack.enter_context(mock.patch.object(stock, "_UNDONE", re.compile(r"(?!x)x")))
        yield
