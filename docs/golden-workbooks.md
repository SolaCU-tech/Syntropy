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

## Held-out cases

`apps/golden/holdout` holds workbooks that nothing is ever tuned on: a pharmacy (formulas, stock,
returned sales) and a tailoring shop (CSV only, balances, customer totals by phone). They don't
run in CI. Score them at the end of each ADR-34 phase:

```
python manage.py run_golden --holdout --scorecard
python manage.py run_golden --holdout --live --scorecard
```

Their baseline on 11 Dec 2026 shows two real gaps, left as found: the pharmacy's In stock
differs from the file's Stock on hand on all 12 products with no question (a silent wrong
value), and the tailoring shop's cancelled orders turn the balance rule into a question
because one cancelled order happens to fit the rule anyway.

After phase 2 (reconciling every worked-out value), the pharmacy has no wrong values and no
questions: its opening stock is settled as an assumption, checked on every product.

After phase 6 (the AI explains rows a rule doesn't fit), the tailoring shop has no questions:
its replayed explanation ("cancelled orders owe nothing") is kept because every one of the 70
orders agrees with it, including the cancelled order that fitted the first rule. A case may
carry `explain.json` (recorded with `--live --record` for CI cases; written by hand for the
held-out ones, so their live run is the real test). The golden suite also runs ApexHaul with
the PR 38 exception search switched off, to show the explanation covers it before phase 7
removes that code.

A question listed with `"optional": true` is correct when a design raises it but isn't
required (a live design may link tables the recording doesn't). It never counts against the
baseline. An optional question with no `table` is matched by its message alone. Every run,
live too, keeps emails in memory, so a case's made-up addresses never reach a mail service.

To look at what the live AI designed, add `--save-design DIR`: the design, checks,
explanations and the query the live Ask built for each question (`ask.json`) are written to
`DIR/<case>/` and the recordings are left alone. `--design DIR` replays such a saved design
(no AI calls), to look into it or check a fix against it:

```
python manage.py run_golden apexhaul --design live --patches-off
```

A live design rarely names things like the recording ("Freight Waybills" for "Waybills"), so
`expected.json`'s tables and fields are found by the sheet and column they read, never by
name. A link where the recording had text is fine for an identifier column: its values are
checked against the linked records' names. A recorded Ask query that matched names as text
follows the link instead when the design has one. When a sheet of repeated names is split
into a name table and a rows table (ADR-35), the expected rows are checked on the rows table,
and the columns kept on the name table are read through each row's link.

## Special cases ADR-34 may retire (phase 7)

`apps/golden/patches.py` lists code written for one workbook pattern before the general
mechanisms existed, and `--patches-off` runs without it. A special case is removed only when
the cases that needed it pass without it with the live AI:

```
python manage.py run_golden apexhaul --live --patches-off --scorecard
python manage.py run_golden --holdout --live --patches-off --scorecard
```

Replayed on 11 Dec 2026: every CI case and the tailoring shop pass with both switched off. The
pharmacy needs the status word list: without it, its returned sales count as sold, and the
reconciliation asks one question about In stock (no silent wrong value). Checks of the AI's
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
