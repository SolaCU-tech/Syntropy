# AI generation (Phase 4)

How Syntropy turns a business description and a few spreadsheets into a draft workspace, and
how to run the Phase 4 exit gate ("Eval set scored") on Windows.

## What happens when the owner presses "Build my workspace"

| Stage the owner sees | What runs | Code |
| --- | --- | --- |
| Reading your files | Each included sheet is parsed (CSV or XLSX), the header row is found, blank and totals rows are set aside and every column is profiled | `apps/ingestion/parsing.py`, `profiling.py` |
| Understanding your business | One AI call returns a *proposal*: tables, fields with plain types, which column each field comes from, and links. The backend, not the model, assigns IDs and machine keys and builds the SSD | `apps/ai/proposal.py`, `prompts.py` |
| Checking the design | The SSD is validated, then a second, independent AI call (a different model by default, ADR-05) reviews the design and can accept, flag or reject it | `apps/ai/qa.py` |
| Matching your records | Deterministic code maps every row into staged records, links them by name, finds possible duplicates and reconciles row counts and money totals with the files | `apps/ingestion/mapping.py` |
| Ready for your review | Review items are stored with stable fingerprints, so the owner's decisions survive every re-run of the mapping | `apps/ingestion/services.py`, `review.py` |

Model output is never trusted. If the answer doesn't match the expected shape after one retry,
or QA rejects the design, the build stops with "We need a bit more information" and a link back
to the description step. Nothing is ever guessed silently: anything that changes a value's
meaning becomes a "must decide" item (ADR-17).

**What goes to the AI provider:** the business description and quick facts, column names, a
few counts per column and at most five sample rows per sheet, plus the fact sheet (ADR-34,
`apps/ingestion/facts.py`): facts code works out from every row, such as which columns are
unique, every value of a column with up to 50 kinds (never dates), which columns hold one value
per repeated name, and how many values of one column appear in another sheet. It is capped at
32,000 characters (about 8,000 tokens) and can be turned off with `AI_FACT_SHEET=false`.
The design AI may also ask for up to 2 rounds of read-only checks on the whole file before it
designs, and the QA AI gets one round of its own (ADR-34, `apps/ai/investigate.py`). Each answer
is a short summary with at most 10 example rows. The AI names each check's arguments as
"name=value" strings, so the answer schema has no optional fields (Gemini refuses a schema
with many: "too many states for serving"). `AI_INVESTIGATION_ROUNDS` (default 2) sets the
rounds; 0 turns the checks off, which also saves 2 AI calls per build on a free-tier key.
When rows of the file disagree with a rule the AI proposed, one more call shows it those rows
(and some that agree) and lets it write a corrected rule with a reason (ADR-34,
`apps/ai/explain.py`). Code keeps the rule only if every row then agrees and its conditions
are on columns of a few kinds; `AI_EXPLAIN_MISMATCHES=false` turns this off.
Never whole files. Text from
the files sits inside `<business_data>` tags and the prompts tell the model to treat it as
data, never as instructions (prompt-injection defence, tested in
`apps/ingestion/tests/test_api.py`). The owner's description and quick facts sit apart in
`<owner_words>`, and the design follows what they say about their own files.

**No sheet or row is lost silently.** Every sheet that holds records becomes a table, or the
design lists it in `left_out_sheets` with a reason (a summary or notes sheet). When a design
leaves a sheet of records out with no reason, it is asked for once more, naming those sheets
(one more call, only then); a sheet still left out is listed under "What we assumed". And a
sheet read only as one record per name keeps one record per row when rows sharing a name
differ in any column the table reads (two branches of one company), so no row's values are
replaced by another's.

**Limits:** files are CSV or XLSX, up to 10 MB each and 10 per workspace. Each workspace has
an AI budget (`AI_WORKSPACE_BUDGET_USD`, default $2) and at most 10 builds a day. Tokens and
cost are recorded per call in `AIUsage`.

## The provider

Gemini is the provider for the early MVP (ADR-11), behind one interface
(`apps/ai/providers/`). Swapping models is a setting; swapping providers is one new class.

| Setting (`backend/.env`) | Default | Notes |
| --- | --- | --- |
| `AI_PROVIDER` | `gemini` | `groq` for testing (below); `fake` runs without a network (tests use it) |
| `GEMINI_API_KEY` | empty | Only ever in `backend/.env`. Never in chat, code or screenshots |
| `AI_PROPOSAL_MODEL` | `gemini-3.5-flash` | $1.50 in / $9.00 out per million tokens (paid tier, checked 29 Nov 2026) |
| `AI_QA_MODEL` | `gemini-3.1-flash-lite` | $0.25 / $1.50. Google shuts this model down on 7 May 2027 |
| `AI_REVIEW_CONFIDENCE_THRESHOLD` | `0.8` | Below this, the design becomes a "must decide" item. Strict on purpose; loosen with eval evidence |
| `AI_WORKSPACE_BUDGET_USD` | `2.0` | Per workspace, all builds together |

**Groq, for testing.** Groq is a second implementation of the same interface
(`apps/ai/providers/groq.py`), added on 7 Dec 2026 so the evaluation can run without Gemini
billing. It doesn't replace Gemini (ADR-11). With `AI_PROVIDER=groq` the defaults are
`openai/gpt-oss-120b` for the proposal ($0.33 in / $0.71 out per million tokens) and
`openai/gpt-oss-20b` for the independent check ($0.17 / $0.36), read from
console.groq.com/docs/models on 7 Dec 2026. `GROQ_REASONING_EFFORT` (low, medium or high,
default medium) sets how hard the gpt-oss models think. Groq keeps API requests for up to 30
days for abuse monitoring unless Zero Data Retention is switched on (console.groq.com,
Settings, Data Controls), and stores data in the United States. Use only the synthetic
evaluation files with it unless ZDR is on and you've decided Groq is acceptable for real data.

**Free or paid key:** on Gemini's free tier, Google uses prompts to improve its products. That
is fine for the synthetic evaluation files, but **real customer data needs a paid
(billing-linked) key**.

## The evaluation set

Eight synthetic cases in `backend/apps/ai/evaluation/cases/`, each with its files, the expected
tables, fields, links, record counts, money totals and review items, and a *gold proposal*:

| Case | What it tests |
| --- | --- |
| 01 denormalized sales | One sales sheet that hides customers and products |
| 02 ambiguous dates | 03/04/2024-style dates that need the owner's decision |
| 03 mixed money | ₦, N, NGN, "1.2k", accounting negatives and unreadable amounts |
| 04 duplicate customers | "Mr Ade", "Ade O." and "Adebayo" |
| 05 header offset and totals | Headings on row 3 and a totals row (XLSX) |
| 06 two files | Customers in one file, sales in another |
| 07 description only | No files: empty tables from the description |
| 08 pharmacy workbook | Several sheets in one XLSX |

`--provider gold` replaces the model with the gold proposal. It checks all the deterministic
code end to end and runs in CI (every case scores 1.00). `--provider gemini` asks the real
model and scores what it proposes.

Each case prints a line as it finishes, and the report shows the time per case and in total,
split into waiting for the AI's answers, pausing before retries, and Syntropy's own work.

Scores per case: tables (F1), fields (found and right type), links (F1), reconciliation
(counts and totals match) and review items (the expected kinds were raised). A table or field
counts when its name matches the expected label or one of its listed aliases, or, failing
that, when it is the only one sharing a meaningful word with them ("Credit transactions" for
"Credit sales"); the report notes every such close match so you can judge it.

## Running the exit gate on Windows

You need a Gemini API key from https://aistudio.google.com/apikey. Do these steps yourself,
on your own PC. Don't paste the key anywhere else.

1. Open PowerShell and go to the project:

   ```powershell
   cd C:\Users\Solabomi\syntropy
   git checkout dev
   git pull
   ```

2. Open the backend settings file in Notepad:

   ```powershell
   notepad backend\.env
   ```

3. Add these two lines at the bottom, putting your key after the `=`. No spaces around the
   `=`, and no quotes:

   ```
   AI_PROVIDER=gemini
   GEMINI_API_KEY=paste-your-key-here
   ```

   Save the file (Ctrl+S) and close Notepad. `.env` is git-ignored, so the key never reaches
   GitHub.

4. Install the new Python packages and update the database:

   ```powershell
   cd backend
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   python manage.py migrate
   ```

5. Run the gold check first. It doesn't use the AI or cost anything:

   ```powershell
   python manage.py run_eval --provider gold
   ```

   Every case should say 1.00.

6. Run the real evaluation and save the report:

   ```powershell
   python manage.py run_eval --provider gemini --save
   ```

   It makes about 16 AI calls (a proposal and a check per case) and should cost well under one US dollar (the report shows the exact cost). The
   report is written to `docs\eval\<date>-gemini.md`. Commit that file:

   ```powershell
   cd ..
   git add docs\eval
   git commit -m "Add Phase 4 evaluation report"
   git push
   ```

### Running the evaluation with Groq instead

If your Gemini key answers "free tier not available", Gemini needs billing switched on for
that Google Cloud project. Until then you can score the evaluation with Groq:

1. Get a key at https://console.groq.com/keys.
2. Open `backend\.env` in Notepad (`notepad backend\.env`) and make the AI lines read like
   this, with your key after the `=`, no spaces and no quotes:

   ```
   AI_PROVIDER=groq
   GROQ_API_KEY=paste-your-groq-key-here
   ```

   If the file has `AI_PROPOSAL_MODEL=` or `AI_QA_MODEL=` lines with Gemini model names,
   delete those two lines, or empty them, so the Groq defaults are used. Save and close.

3. In PowerShell, from `backend` with the venv active:

   ```powershell
   python manage.py run_eval --provider groq --save
   ```

   On Groq's free plan each model allows only a few thousand tokens a minute, so you'll see
   some `429 Too Many Requests` lines. Syntropy waits as long as Groq asks, up to
   `AI_MAX_RETRY_WAIT_SECONDS` (default 20), and tries again.

   The report is written to `docs\eval\<date>-groq.md`. Commit it as in step 6 above. To go
   back to Gemini later, set `AI_PROVIDER=gemini` again.

## Trying it in the app

Start the app as in the README (Docker, `runserver`, `npm run dev`) and also start a Celery
worker in its own terminal, because builds run as background jobs:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
celery -A config worker --pool=solo --loglevel=info
```

Then sign up with a new email at http://localhost:5173/signup. A new account goes straight to
"Tell us about your business" (the verification email lands in Mailpit, http://localhost:8025). Files you upload are stored in MinIO (http://localhost:9001,
bucket `syntropy-uploads`).

Once nothing needs a decision, **Activate workspace** (owner or admin) brings the records in.
That needs the Celery worker too; see "Activation" below.

## Activation (Phase 5)

Pressing **Activate workspace** queues a background job (`syntropy.activation.run`,
`apps/ingestion/activation.py`) and the review screen waits for it, then opens Home.

1. Mapping runs again with the owner's decisions: the same code the review screen showed, so
   what is imported is exactly what they reviewed.
2. In one database transaction: the draft design is published; every table is imported
   through the record store (`import_tables`, links to records in the same import allowed);
   records with something still unread get a **Needs check** flag (`record_flags`); each
   record keeps the file and rows it came from (`record_origins`); the counts and money
   totals are read back from the database and must equal the review's reconciliation; the
   workspace becomes Active.
3. Any failure rolls all of that back. The owner sees why (for example "1 record(s) in Sales
   couldn't be saved, so nothing was imported. This field is required.") and can try again.

Record IDs are derived from the build and each record's place in the source, so a retried
job can never create a second copy. After activation the review can't change any more.

Flagged records show a **Needs check** badge, every table has a Needs check filter
(`?needs_check=true`), Home lists the counts under "Needs your attention", and the record page
says why and offers **Mark as checked**.
