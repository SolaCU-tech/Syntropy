# Golden workbooks

The golden workbooks are whole-pipeline tests. Each one is a real-looking business file that
goes through everything an owner does: describe the business, upload the files, let the AI
design the workspace, answer the review, activate, then open tables, ask questions and look
at the starter reports. Every value Syntropy shows is compared with an answer worked out from
the spreadsheet itself, never from Syntropy's own output.

They run in CI on every pull request (the "Golden workbooks" step of the backend job). In CI
the AI's answers are **replayed** from recordings, so the run is the same every time and costs
nothing.

## The cases

| Case | Business | What it tests |
| --- | --- | --- |
| `greenbasket` | Grocery (Sola's workbook) | 11 sheets, stock on hand, wholesale prices, cancelled/returned sales |
| `timbercraft` | Furniture workshop (Sola's workbook) | Credit sales and repayments, formulas with no saved results, aging |
| `clinic` | Family clinic | Saved results, a title row and a TOTAL row, phone numbers as text, VLOOKUP |
| `school` | School fees | `SMS/2024/001` admission numbers, a repeated student name, SUMIFS by term |
| `logistics` | Haulage | No saved results, waybills with a leading 0, INDEX/MATCH, ROUND |
| `salon` | Hair salon (CSV only) | No formulas: the AI's own rules, `₦` amounts, `1k`, `10%`, name variants |
| `shop` | Provisions shop (one CSV) | Receipts with many items split out of one sales log, walk-in sales |
| `preorder` | Plantain chips preorders (Sola's file) | A hand-kept list: unlabelled =SUM rows (one a subtotal), a headerless side list in I-J, `p`/`un` codes shown as Paid/Unpaid, "5 ripe 5 unripe" and "all ripe" read as numbers (also from a careless design like the live run of 23 Dec), record numbers as names, no stock report from orders. The design is hand-written to the prompt's rules, then replayed |
| `apexhaul` | Haulage (Sola's workbook) | Values only: AI rules checked on rows, cancelled waybills as a rule's exception, questions across tables (clients who never used credit, matched by name; client branches repeat a name) |

Each case checks:

- every record of every table, field by field, including worked-out values;
- table totals, stock ("In stock" against the file's stock on hand), links pointing to the
  right records, unique fields that never repeat, choice lists holding every value in the file,
  and codes, phone numbers and receipt numbers kept as text;
- the review: every question the owner should be asked, and **no other question**;
- Ask answers to a set of questions, and the starter reports;
- adding a new record: its worked-out values, and the totals it changes elsewhere.

## The scorecard (ADR-34)

Every run also scores each case: the questions the owner was asked, the assumptions made,
unexpected and missed questions, wrong values, **silent wrong values** (wrong values in a field
the review never asked about), and the AI calls, cost and seconds the design took. Print it as
a Markdown table:

```
python manage.py run_golden --scorecard
```

`apps/golden/scorecard.json` is the baseline. ADR-34 promises owners are asked fewer questions,
not more, so a case that asks more questions than its baseline fails. After a change that
rightly lowers a case's questions, save the new baseline with `--save-baseline`.

## Saved live runs

Sola's live Gemini runs of ApexHaul (`--live --save-design`) are kept in
`apps/golden/tests/data/live/<case>-<date>/` and replayed in CI by
`test_saved_live_runs_replay_clean`: design, checks, explanations and the live Ask's queries.
They must give no problems and no review questions. They replaced the held-out workbooks
(pharmacy, tailoring), removed on 20 Dec 2026 at Sola's request.

## Special cases ADR-34 may retire (phase 7)

`apps/golden/patches.py` lists code written for one workbook pattern before the general
mechanisms existed, and `--patches-off` runs without it. A special case is removed only when
the cases that needed it pass without it with the live AI:

```
python manage.py run_golden apexhaul --live --patches-off --scorecard
```

Replayed on 11 Dec 2026: every CI case passes with both switched off. The status word list
stays for now: a test pharmacy (since removed) showed that without it, returned sales count as
sold and the reconciliation asks one question about In stock (no silent wrong value). Checks of the AI's
answer against the file (every distinct value becomes a choice, unique marks checked against
repeats) are the backend validating the AI (ADR-06) and stay.

## Running them

All cases, replayed (what CI runs):

```
cd backend
pytest -m golden
```

One case, with every difference listed:

```
python manage.py run_golden salon
```

### Live AI run (opt-in)

This asks the AI provider in your `.env` (`AI_PROVIDER`, `GEMINI_API_KEY`) for the design and
every Ask answer, and scores what it says against the same expected answers. It costs about 2
AI calls per case plus 1 per Ask question. On the free tier Gemini may answer "busy" or
"quota", so run one case at a time:

```
python manage.py run_golden greenbasket --live
```

A live run often shows differences that are only naming (the AI calls a table "Orders" where
the recording says "Sales"). Read them as a score, not as bugs. If a prompt change makes a
recording out of date, `--live --record` saves the AI's new design as the recording. Check the
case passes afterwards before you commit it.

Nothing is kept: each case runs in a database transaction that is rolled back.

## How the expected answers are made

Each case has a builder in `backend/apps/golden/build/` (`python -m apps.golden.build.salon`).
A builder writes the business's files from seeded data and works out the expected values in
plain Python. For workbooks, LibreOffice recalculates the file (`soffice --headless`) and the
build stops if Python and LibreOffice disagree on any cell. The case folder then holds:

- `files/`: the uploads;
- `proposal.json`: the AI design that is replayed;
- `expected.json`: every record, plus the curated checks (totals, review questions, Ask, reports,
  new records);
- `case.json`: the business description and the date the case runs on.

You only need LibreOffice to rebuild a case, not to run the tests.

## Known gaps

A case can list known gaps in its notes (`known_gaps` in expected.json): they are printed with
its results rather than failing. None are listed now.

## Rules for new cases

- No business-specific code in Syntropy to make a case pass. A fix must work for any business.
- Expected values come from the files, never from what Syntropy produced.
- Top-N questions must not have a tie at the cut-off (the build stops if they do).
