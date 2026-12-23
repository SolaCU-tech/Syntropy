# Syntropy — Project Brief and Design Specification

> Repo copy of the Claude Doc (exported 24 Nov 2026, Phase 3.5 and engineering conventions synced 29 Nov 2026). The Claude Doc in the Syntropy Project is the master; update both together when a decision changes.

Nov 24, 2026 · @Akande Solabomi

## 1. How to use this document

This is the single source of truth for building Syntropy. It combines the SRS v0.2 (6 November 2026) with the product and design decisions agreed on 24 November 2026, and it supersedes the SRS wherever the two differ.

- **For Claude in the Syntropy Project:** read this first in every new chat. Build what it says, respect the statuses below, and do not reverse a decision marked Agreed or Superseded without Sola saying so explicitly.
- **For Sola:** keep it in the Project files and in the repo at `docs/syntropy-spec.md`. Update it when a decision changes, instead of letting chats drift.

**Status labels** (from the SRS change-control rule):

| Label | Meaning |
| --- | --- |
| Agreed | Decided. Build to it. |
| Provisional | Current plan, but a test or benchmark can still change it. |
| Recommended | Proposed by Claude, not yet confirmed by Sola. |
| Deferred | Wanted, but not in the current phase. |
| Superseded | Was decided once, now replaced. Kept so it isn't accidentally revived. |
| Open | Not decided. Needs an answer before the work that depends on it. |

Implementation suggestions are not product requirements until marked Agreed.

After the MVP demo target passes (section 21), plan and record updates in the Claude Doc, and keep this document describing the system as built.

## 2. Product overview

Syntropy is a multi-tenant SaaS web app that turns a small business's messy records into a working business database, then helps the owner run and understand the business from it.

**The problem.** Many Nigerian SMEs keep records in scattered spreadsheets, WhatsApp messages and paper notebooks. Totals are hard to trust, nobody knows who owes what, and answering "what sold best last month?" takes hours.

**What Syntropy does**

1. The owner uploads CSV/Excel files and describes the business in plain language. Handwritten ledger photos come in a later phase.
2. AI proposes a normalized structure (tables, fields, relationships) and maps the records into it. An independent QA pass checks the result, and deterministic code reconciles counts and totals.
3. The owner reviews anything uncertain, then activates the workspace.
4. The team works in familiar tables and forms (online or offline), asks questions in plain English, and gets reports, dashboards and insights.
5. Over time, AI suggests improvements to the structure. Nothing changes without the owner's approval.

**Target users.** Owners and staff of small and medium businesses with fragmented, unstructured or paper-based bookkeeping, starting in Nigeria (₦, day-first dates, intermittent connectivity).

**The name.** Syntropy is the tendency toward order, the opposite of entropy. The product takes a scattered pile of records and returns order.

**Core principle.** AI proposes, the business approves, and the backend validates and executes. AI never runs SQL, never invents business facts, and never changes structure on its own.

**What success looks like**

- A non-technical owner goes from upload to a working workspace without seeing SQL, JSON or database terms.
- Imported record counts and money totals match the source files, or every difference is shown.
- Staff record daily sales on a phone, including with no connection.
- The owner gets a useful answer to a plain-English question about their own business.
- No business ever sees another business's data.

## 3. History of the idea and superseded decisions

Syntropy has changed shape three times; the hosted SaaS is the current, agreed direction as of 24 November 2026.

| When | Stage | What it was |
| --- | --- | --- |
| Nov 2026 | Current | Hosted SaaS per the SRS, with the UX, Ask-in-MVP and offline-entry decisions in this document. Building starts in a dedicated Claude Project. |
| Oct–Nov 2026 | SRS v0.1–0.2 | Pivot to AI-adaptive multi-tenant workspaces: LLM-proposed schemas, JSONB storage, forms, queries, reports, approved adaptations. ZIP export explicitly excluded. |
| Sep 2026 | Schema converter | Chosen as Sola's second portfolio project over an algorithm evaluator. Upload CSV/Excel, infer schema with heuristics, generate Django models with Jinja2, download a ZIP. |
| Earlier | Hackathon concept | Original "Syntropy" idea: can informal Microsoft Access or spreadsheet setups become real production systems? Included a Canva mockup flow. |

**The original mockup flow** (still the spirit of the product): name the business → upload records → detect business type, entities and relationships with a confidence score → choose modules → preview a live dashboard → export or deploy.

**Superseded decisions.** Do not revive these without Sola's explicit say-so.

- **Downloadable ZIP** of generated Django models, Postgres schema, docker-compose, admin and fixtures → replaced by one shared SaaS app (ADR-01).
- **Heuristic, rule-based inference as the primary intelligence** → replaced by AI-powered generation (ADR-04). Deterministic code still does profiling, validation, reconciliation and query execution.
- **Jinja2 code generation** → no code is generated; the SSD drives a shared runtime.
- **Raw Access (.accdb/.mdb) parsing** → not planned. CSV and XLSX are the inputs; Access users export first.
- **Guided setup wizard as a later add-on** → absorbed into the onboarding flow (section 16).
- **Teal as the primary colour, violet for AI** (ADR-15) → replaced by navy as the brand colour, gold as the accent and teal for AI and analysis (ADR-28). Violet no longer has a special meaning.

**Kept from earlier stages:** the user always reviews uncertain AI output before it becomes fact; column names are sanitized into safe machine keys; spreadsheet cells are treated as untrusted (CSV/formula injection); money is never a float.

## 4. Decision register

ADR-01 to ADR-14 come from the SRS; ADR-15 to ADR-27 were added on 24 November 2026, ADR-28 on 26 November 2026, ADR-29 and ADR-30 on 9 December 2026, ADR-31 to ADR-33 on 10 December 2026, ADR-34 on 11 December 2026, and ADR-35 on 18 December 2026.

| ID | Decision | Status |
| --- | --- | --- |
| ADR-01 | One shared Syntropy SaaS app with separate business workspaces; no generated Django apps or ZIP exports | Agreed |
| ADR-02 | React + TypeScript frontend; Django REST Framework backend | Agreed |
| ADR-03 | PostgreSQL primary database | Agreed |
| ADR-04 | AI-powered schema generation; no rule-based inference engine as primary intelligence | Agreed |
| ADR-05 | Independent generation QA, separate from recommendation/adaptation | Agreed |
| ADR-06 | AI-adaptive schemas: AI proposes, business approves, backend validates and executes | Agreed |
| ADR-07 | Versioned, storage-independent logical schema spec (SSD) and registry | Agreed direction |
| ADR-08 | JSONB business records plus native relational metadata and links for the first prototype | Agreed for the MVP (24 Nov 2026, after the Phase 2 benchmark; `docs/storage-decision.md`), with a database trigger that checks types and required fields against the published schema. Was Provisional |
| ADR-09 | Dynamic physical tables / schema-per-tenant kept as an alternative | Fallback behind the storage adapter; benchmarked faster but not adopted for the MVP; revisit at Phase 5 (`docs/storage-decision.md`). Was Under evaluation |
| ADR-10 | Modular Django monolith plus async workers; no premature microservices | Recommended baseline |
| ADR-11 | Gemini API as the AI provider for the early MVP, behind a provider interface so another model can be swapped in; a consumer subscription does not cover API use | Agreed for the early MVP (2 Dec 2026, Sola). Was Candidate. Pricing and data terms checked 29 Nov 2026 (section 7); real customer data needs a paid key |
| ADR-12 | Django ORM for platform entities; storage adapter for dynamic business records | Recommended baseline |
| ADR-13 | Forms, queries, reports and dashboards are core workspace capabilities | Agreed |
| ADR-14 | No interruptions during AI generation; review before activation when ambiguity or data risk warrants it | Agreed; review rule defined in ADR-17 |
| ADR-15 | Primary colour teal; violet reserved exclusively for AI-generated content | Superseded by ADR-28 (26 Nov 2026). Was Agreed (teal "for now") |
| ADR-16 | Navigation labels: Home, Tables, Forms, Ask, Reports, Suggestions, Imports, Activity, Settings | Agreed; replaces SRS §8 names |
| ADR-17 | Review rule: "must decide" items block activation; low-risk choices auto-apply and are listed as undoable assumptions | Agreed; closes SRS open item "Review UX" |
| ADR-18 | Natural-language Ask (FR-14) is in the MVP | Agreed; was "Next" |
| ADR-19 | Offline data entry (create and edit records via forms, sync later) is in the MVP | Agreed |
| ADR-20 | Handwritten ledger capture stays after the MVP | Agreed (Later) |
| ADR-21 | UI written for business owners by default, with a per-user technical toggle | Agreed |
| ADR-22 | Visual style: clean, light and friendly; dark mode as tokens, shipped later | Agreed |
| ADR-23 | Insight numbers are computed deterministically by the backend; an LLM may only phrase them | Agreed |
| ADR-24 | Session-cookie auth with CSRF on a shared domain, not browser-stored JWTs | Recommended |
| ADR-25 | Money and decimals travel as strings in the API and are never JS floats | Agreed (follows SRS §7.3) |
| ADR-26 | OpenAPI schema (drf-spectacular) generates the frontend's TypeScript types | Recommended |
| ADR-27 | Offline sync uses client-generated record UUIDs, idempotency keys and optimistic concurrency | Recommended |
| ADR-28 | Colour direction "Midnight Navy & Champagne, with Teal Intelligence": navy is the dominant brand colour, gold a sparing accent, teal marks AI and analytical content, the workspace stays light; AI suggestions, extracted facts and verified records look different (section 14) | Agreed (26 Nov 2026), including the hex values in section 14; replaces ADR-15. Success green and warning amber stay as they are and are revisited once real screens exist |
| ADR-29 | Stock on hand is worked out, never typed in: a worked-out ("balance") field equals the last stock count plus stock received minus quantity sold, counting only movements recorded after that count (section 8) | Agreed (9 Dec 2026, Sola) |
| ADR-30 | A table with no unique attribute of its own gets a record number the server gives (for example TLR-001): counted per table, never reused, never typed in (section 8) | Agreed (9 Dec 2026, Sola): only when no other field is unique. The format (prefix from the table name, three digits) and numbering at sync for offline records are Recommended |
| ADR-31 | A receipt with many products is two tables: the receipt (one record per receipt number, with the customer, date and payment) and its items (one record per product line, with quantity and price) joined by a "lines" link; items are added in the receipt's own form and deleted with it (section 8) | Recommended (10 Dec 2026): Sola asked that one sale can hold many products |
| ADR-32 | Values are worked out across tables, never retyped: four kinds of worked-out field (fill from a link, choose by a condition, calculate in the row, total from linked records) built from the business's own tables and links for any kind of business; the AI turns the spreadsheet's formulas into these rules and the owner confirms them at review (section 8). Extends ADR-29 | Agreed (10 Dec 2026, Sola), with the 10% editor limit. Sola's choices: prices kept as on the day of the record; wholesale/retail chosen by the AI from the sales channel and quantity; staff may change filled-in prices to an extent; product and inventory tables stay separate |
| ADR-33 | Questions across tables, like SQL joins, for any business: from a record to the records of another table that belong to it, by a link or, where there is no link, by a field holding the same value (no case or extra spaces). Three uses: "has none / has at least one / a count or total compared with a number" filters, optionally narrowed by conditions on those records; counts and totals of them as columns in a list of records (zero when there are none); and value matching. They run only as EXISTS tests and per-record subqueries, so a base record is never repeated and totals can't double; at most 3 per question, one level deep, same read-only role, cost budget and timeout, and only tables the member may see (section 10) | Agreed (10 Dec 2026, Sola: all three, including value matching) |
| ADR-34 | Investigate before designing, reconcile after building: the design AI and the independent QA AI each investigate the whole uploaded file with read-only checks before they decide, and cite the evidence; after the build, every worked-out value is compared with the file's own numbers, and a difference the AI can't explain with checked evidence becomes one question per field, never a silent wrong figure. The AI gains no power to change data or structure (ADR-06). Owners are asked fewer questions than before, not more: the golden scorecard holds each case to its question count when ADR-34 began. Built in 7 phases (section 7) | Agreed (11 Dec 2026, Sola: all 7 phases, and the QA AI gets the same read-only tools). Replaces one-off fixes for workbook patterns |
| ADR-35 | Names that repeat with rows that differ: when a sheet lists one name on several rows (a client once per branch) and those rows differ, it holds two things, and the design splits it into a table of one record per name, holding the columns that are the same on every row of a name (what other sheets link to by name), and a table of one record per row, holding the columns that differ, each linked to its name. The design AI decides this itself from the file facts and names both tables in the business's words; when it doesn't, the backend makes the split (rows table "<name> entries") rather than keep only the first row of each name or link a sale to one arbitrary row. Shown under "What we assumed"; no review question | Agreed (18 Dec 2026, Sola: "Split into Clients + Accounts", and the AI decides it itself) |

## 5. Users, roles and scope

Four roles exist per workspace; the MVP now includes Ask, offline entry and basic insight cards on top of the SRS MVP.

**Roles** (SRS §3.1). The permission matrix below is Recommended until confirmed; the SRS lists the full RBAC matrix as Open. Per-table access is Agreed (8 Dec 2026): owners and admins always see every table; the owner or an admin can limit each editor and viewer to some tables. A table someone can't see behaves as if it doesn't exist (records, forms, lookups, queries, Ask, reports, insight cards and Activity), except that the names of records it links to can still be shown and picked (a sale's customer). Only the owner can make or change an admin. Invitations go by email, last 7 days and must be accepted with the invited address.

| Action | Owner | Admin | Editor (staff) | Viewer |
| --- | --- | --- | --- | --- |
| Billing, delete workspace | Yes | No | No | No |
| Approve schema changes and activate workspace | Yes | Activate only | No | No |
| Manage members and roles | Yes | Yes | No | No |
| Import data, edit structure labels | Yes | Yes | No | No |
| Create and edit records (online and offline) | Yes | Yes | Yes | No |
| Delete records | Yes | Yes | Own records only | No |
| See tables and their records | All | All | All, or the tables chosen for them | All, or the tables chosen for them |
| Ask questions, run reports | Yes | Yes | Yes (permitted tables) | Yes (permitted tables) |
| Save reports and dashboards | Yes | Yes | Yes | No |
| Export CSV/PDF | Yes | Yes | No | No |

**In scope** (SRS §3.2): workspace setup, auth and RBAC; CSV, Excel and business descriptions as input; AI schema inference, normalization, relationships, mapping and population; independent QA; dynamic tables; schema-driven forms; filters and AI-assisted queries; reports, charts, dashboards and exports; AI recommendations with previews, approvals, version history and audit logs. Handwritten ledgers are a required capability, phased after the MVP.

**Excluded from the MVP** (SRS §3.3): exporting a separate Django app per business; unrestricted user SQL or LLM-executed SQL; autonomous destructive migrations; fine-tuning or a vector database as a dependency; full-scale handwriting ingestion.

**Functional requirements.** Priorities updated on 24 November 2026; changes are marked.

| ID | Requirement | Priority |
| --- | --- | --- |
| FR-01 | Create organization, workspace and membership with tenant-scoped authorization | MVP |
| FR-02 | Accept CSV/XLSX and natural-language business context; preserve originals and provenance | MVP |
| FR-03 | Profile source columns and samples; generate a logical schema through an LLM | MVP |
| FR-04 | Normalize entities; define fields, types, keys, cardinality and delete policies | MVP |
| FR-05 | Add only structurally necessary fields; never fabricate business facts | MVP |
| FR-06 | Independent QA of schema, mapping and data before activation | MVP |
| FR-07 | Track uncertain extraction/mapping and present review before committing ambiguous values | MVP |
| FR-08 | Populate records transactionally; reconcile source and import counts and totals | MVP |
| FR-09 | Show logical tables as familiar rows and columns regardless of storage | MVP |
| FR-10 | Generate create/edit forms with required, type, range, enum and relationship validation | MVP |
| FR-11 | Filters, search, sorting, pagination and structured read-only queries | MVP |
| FR-12 | At least one useful business-specific report and dashboard | MVP |
| FR-13 | Persist reusable report and query definitions with schema references | MVP (was Next; needed by Ask's "Save as report") |
| FR-14 | Translate natural-language questions to constrained query specs (Ask) | MVP (was Next) |
| FR-15 | Generate schema change proposals with plain-language impact summaries | Next |
| FR-16 | Explicit approval and backend validation before any schema change | Next |
| FR-17 | Safe additive changes first; version and audit all changes | Next |
| FR-18 | Digitize handwritten ledgers with image-capable models and reconciliation | Later |
| FR-19 | Export permitted tables/reports to CSV, reports to PDF | Next |
| FR-20 | Offline record entry: create and edit records via forms with no connection, then sync safely | MVP (new) |
| FR-21 | Insight cards from deterministic detectors (period change, debtors, low stock) | MVP (new) |
| FR-22 | Owner-language UI with a per-user technical toggle | MVP (new) |
| FR-23 | Data-quality panel: missing values, duplicates, orphaned links, flagged records | Next (new) |
| FR-24 | Custom dashboards with pinned charts | Next (new) |

## 6. System architecture and multi-tenancy

Syntropy is one modular Django monolith with async workers (ADR-10), and every business-data operation runs inside a server-verified workspace context.

**Every request passes the workspace resolver before touching data**

```mermaid
flowchart TB
  client["React app (PWA)<br/>Tables, forms, Ask, reports, insights; offline queue in IndexedDB"]
  subgraph monolith["Django + DRF modular monolith"]
    direction LR
    auth["Auth + membership<br/>checks every request"] --> resolver["Workspace resolver<br/>sets tenant context"] --> registry["Registry + SSD<br/>active schema version"] --> storage["Storage + query<br/>scoped reads, writes"]
    ingest["Ingestion + review"]
    reports["Reports + insights"]
    sync["Offline sync"]
    audit["Audit + activity"]
  end
  client -- "DRF API, session cookie + CSRF" --> monolith
  monolith --> celery["Celery + Redis<br/>generation, QA, import"]
  celery --> ai["AI provider<br/>Gemini"]
  monolith --> pg["PostgreSQL<br/>records + metadata"]
  monolith --> s3["Object storage<br/>uploads and exports"]
  style resolver fill:#dbeafe,stroke:#2f6fdb
```

*System architecture · request path and supporting services. (Diagram redrawn in Mermaid from the Claude Doc for the repo copy.)*

Requests flow left to right through the top row; the resolver (highlighted) is the tenant-isolation checkpoint. Long work runs on Celery workers, which are the only path that sends data to the AI provider apart from Ask's schema-only calls.

**Request path** (SRS §7.6): authentication identifies the user → membership and permission checks for the requested workspace → the Tenant/Workspace Resolver sets a trusted workspace context → the Workspace Registry supplies the active schema version and storage location → the Storage or Query Engine performs a workspace-scoped operation. The client never chooses a workspace on trust.

**Workspace Registry.** Independent of storage, it maps each workspace to its active schema version, logical tables and storage configuration. The MVP uses one shared PostgreSQL database; the registry keeps an abstraction so selected workspaces can later move to their own schema or database without changing the API.

**Background jobs** carry and revalidate the workspace ID and permissions; they never trust client-supplied values. Generation, QA, imports, insight refreshes and large exports run as jobs; sync batches run inline when small and as jobs when large.

**Environments** (Recommended): local via Docker Compose (Django, Celery, PostgreSQL, Redis, MinIO for object storage, Vite dev server); hosting chosen in Phase 5.

## 7. AI generation, QA and adaptation

The LLM proposes structure and mappings as validated JSON; deterministic Python and PostgreSQL do everything that must be exact.

**Pipeline** (SRS §5.1), one Celery job per generation, retry-safe and idempotent:

1. Upload → private object storage (originals kept for provenance).
2. Deterministic parsing and profiling: sheets, header detection, row counts, per-column type candidates, null rates, distinct counts, sample values, money and date pattern detection, formula-like cells flagged.
3. LLM schema proposal: business description + column profiles + representative samples + allowed logical types → draft SSD + source mapping. Never SQL.
4. SSD validation (Pydantic): structure, types, references, naming, limits.
5. Independent QA: a separate context (optionally a different model) checks entities, cardinalities, fidelity and ambiguous assumptions.
6. Mapping and reconciliation: transform source values, compare counts and key totals with the source, and collect every uncertainty.
7. Review of material uncertainty by the owner (ADR-17, section 17).
8. Controlled transactional import.
9. Workspace activation; first reports and insights are created.
10. Later: suggestions and approved adaptations.

**AI contracts** (SRS §5.2)

- **Generation engine:** input is description, field profiles, samples and allowed types; output is a structured schema plus source mapping, as JSON matching a published schema. Uses the provider's structured-output mode.
- **QA engine:** independent review pass. It may reject, flag or annotate; it never silently fixes.
- **Adaptation engine:** emits constrained change operations (`add_table`, `add_nullable_field`, `add_relationship`, …) with rationale, evidence, impact and risk.
- **Ask engine (new, MVP):** turns a question plus the workspace's SSD (names and types, not record data) into a query AST. Returns a clarifying choice when ambiguous, and abstains when the data can't answer.
- **Insight phrasing (new, optional):** turns a computed finding (numbers already fixed) into one plain sentence. Output is checked to contain exactly the supplied numbers.
- **Abstention is allowed everywhere.** Low confidence or contradictory inputs never silently become facts.

**Messy real-world data the pipeline must handle** (recommended from the SRS review; currently under-specified):

- Ambiguous dates such as 03/04/2024; detect the column's convention, default day-first, flag when both readings are valid.
- Money written as "₦1,200", "1.2k", "N1200", "paid half"; parse what is certain, flag the rest.
- Entity resolution: "Mr Ade", "Ade O." and "Adebayo" may be one customer; propose merges, never merge silently.
- Denormalized sheets: one sales sheet holding customer, product and sale columns must be split into Customers, Products and Sales with links.
- Headers not on row 1, merged cells, totals rows inside data, blank spacer rows.
- Hand-kept sheets (20 Dec 2026, from a preorder list Sola tested): an unlabelled row that only adds up rows above it (=SUM(C2:C17), or numbers alone equal to the sum of three or more rows directly above, with no words on it) is a totals row, never a record and never the column's formula, and a subtotal is checked against the rows it covers. A block of columns set apart by empty columns, with no header of its own or rows that don't line up with the main table's, is read as a separate list ("Sheet1 (columns I-J)") that the design makes into a table or leaves out with a reason; it is never extra columns of the main table.
- The design has a say where code alone can't tell, and code checks each choice against the file (ADR-06): `skip_rows` for other rows that aren't records (kept unless the row leaves empty a column 90% of rows fill, or holds at most half a usual row's cells; at most a tenth of the rows; undoable at review); `option_labels` for coded choices (p shown as Paid; each code must be a choice from the file, still reads in, and no two choices share a label); a title that names records (a title whose values mostly repeat is dropped; then a text column filled on 80% of rows with mostly different values, else the record number, names each record); and `starter_reports` per table, kept as `starters` in the SSD (s.8). Old designs without these keep the structure rules.
- What the owner says about their own files is followed (23 Dec 2026, from Sola's second preorder run): the description and quick facts go to the AI as the owner's words, apart from the files' text, which stays untrusted data. The design lists each request and how it follows it (shown under What we assumed), and the independent QA lists anything the design goes against; then the design is made once more, and what it still misses is a review question. The owner's words decide the design only, never the output format or the safety rules.
- One choice per code: plain choices beside the file's codes ("Paid, Unpaid" beside p, un) are joined into one choice each. Codes of up to three letters the design leaves unexplained are asked about once, in one small AI call with the owner's words; a code whose meaning isn't clear stays as written.
- Counts written in words ("5 ripe 5 unripe", "all ripe") become a number field per kind at setup: the AI names the kinds, or code finds two or more kinds each counted in at least three rows. "All ripe" or "ripe" is the row's whole quantity and 0 of the other kinds; text that doesn't clearly say ("jar. 6800", blank) leaves the numbers empty and is kept as text. A later import with the same column is read the same way.

**Investigate and reconcile** (ADR-34, Agreed 11 Dec 2026). Patching one workbook pattern at a time doesn't scale, so the pipeline gains two general mechanisms instead, built in seven phases with one pull request each:

1. **Scorecard and held-out workbooks.** Every golden case reports the questions the owner was asked, the assumptions made, wrong values, silent wrong values (wrong with no question about them), AI calls, cost and time (`run_golden --scorecard`). `backend/apps/golden/scorecard.json` is the baseline from 11 Dec 2026, and the golden test fails when a case asks more questions than its baseline. The two held-out workbooks (a pharmacy and a tailoring shop) were removed on 20 Dec 2026 at Sola's request; Sola's saved live Gemini runs, replayed in CI, take their place.
2. **Reconcile every worked-out value** against the same column in the file, row by row, with no AI call. Built: before the review, the records are imported for real in a savepoint, every worked-out value is read back as the workspace shows it, and the import is rolled back (`apps/ingestion/reconcile.py`). A balance with no column of its own (In stock) is compared with the file's worked-out column moved by the same links (Stock on hand). An opening stock (a count taken before the file's movements) is settled by code when it makes every row agree, as an undoable assumption. Anything else is one question per field with examples: use Syntropy's rule, or keep the file's numbers typed in. A field already asked about isn't asked twice, and rows with an open question are left out until it is answered.
3. **Fact sheet:** whole-file facts worked out by code (full value lists, uniqueness, repeats, values that stay the same within a repeated name, matches across sheets) go into the design prompt. Built (`apps/ingestion/facts.py`): capped at 32,000 characters, dates never listed, the QA sees it too; `AI_FACT_SHEET=false` turns it off. The 10 golden workbooks' sheets are 1,600 to 30,000 characters.
4. **Designer's checks:** the design AI may ask for up to 15 read-only checks a round, for at most 2 rounds, from a fixed menu, and cites them as evidence at review. Built (`apps/ai/investigate.py`): values, unique, same within a name, match across sheets, compare a total, rows where, what rows share, try a rule. Asked for in the JSON answer, so any provider works; each answer is capped at 2,500 characters. The checks and answers are kept with the build (`proposal.investigation`) and the design cites them in What we assumed.
5. **QA's own checks:** the QA AI gets the fact sheet and the design, but not the designer's checks or reasoning, runs its own round of checks, and cites them for every issue. It still never fixes anything. Built: one round on the QA model. A warning or error that cites a check is a must-decide question with that evidence attached; when the QA ran checks and an issue cites none, it is listed as an assumption instead. The full reconciliation (phase 2) runs after the QA, so the QA sees the builder's rule checks, not the reconciliation.
6. **Explaining mismatches:** one AI call explains the rows an AI rule doesn't fit, as a corrected rule in the same column-name formulas with a one-line reason. Built (`apps/ai/explain.py`, `formula_rules.apply_explanation`): the call is made only when some rows disagree with an AI rule, and shows the AI the rows that disagree, some that agree, and the columns of a few kinds. Code keeps the corrected rule only when it fits every row the first rule was checked on (so a row that happens to fit the first rule, such as a cancelled order already paid back, is fine as long as the corrected rule gives its value too), reads no value of its own column, and each condition it adds holds on at least two rows of a column of a few kinds (a status, a type), so it can't name odd rows one by one. A kept rule is an undoable assumption with its reason; otherwise the owner is asked as before. `AI_EXPLAIN_MISMATCHES=false` turns it off. Differences found after mapping (phase 2) are still asked, not explained by the AI.
7. **Retiring special cases** (such as the one-shared-value exception and the "didn't happen" status word list) once the scorecard shows the general mechanisms cover them. Built so far: `run_golden --patches-off` runs without them (`apps/golden/patches.py`). Replayed, the one-shared-value exception is covered by phase 6; the status word list is not (a test pharmacy's returned sales were asked about), so it stays. Code is removed only after a live run shows the cases pass without it. Checks of the AI's answer against the file (choice lists, unique marks) are validation (ADR-06), not special cases, and stay.

Each phase's exit gate: silent wrong values go down, and no case gets more review questions than its baseline. Investigation adds about 2 to 4 AI calls per build; `AI_INVESTIGATION_ROUNDS=0` turns it off for quota-limited testing. The proposal with costs and limits is in the Claude Doc "Proposal: Investigate before designing, reconcile after building".

**Provider.** Gemini API for the early MVP (ADR-11), behind one provider interface (`apps/ai/providers/`) so another model is a setting and another provider is one class. Checked 29 Nov 2026 on Google's pricing pages: paid-tier prices per million tokens are $1.50 in / $9.00 out for `gemini-3.5-flash` (the proposal) and $0.25 / $1.50 for `gemini-3.1-flash-lite` (the independent QA, a different model per ADR-05; shut down by Google on 7 May 2027, so pick its successor before then). Free-tier prompts are used to improve Google's products and paid-tier prompts are not, so real customer data needs a paid, billing-linked key; the free tier is only for the synthetic evaluation set. Rate limits depend on the billing tier and data residency for Nigeria is unverified. Tokens and cost are tracked per call against a per-workspace budget (default $2). A Groq provider (gpt-oss models) sits behind the same interface for testing only (7 Dec 2026), so the evaluation can run without Gemini billing; it does not change ADR-11. Details: `docs/ai-generation.md`.

**Handwriting** (Later, SRS §5.3): keep source images, link extracted cells to image locations, flag illegible entries, reconcile totals, never invent values. Phase 7 (21 Dec 2026): each page is read twice (the proposal model, then the QA model for the same columns); code reads numbers from what was written, flags illegible, unsure and disagreeing cells and rows only one reading saw, and checks written totals against their columns; a person checks the page before anything is saved. Accuracy gate: at least 95% of cells right and no wrong cell unflagged, scored by `run_ledger_eval` (`docs/ledgers.md`).

## 8. Syntropy Schema Definition (SSD)

The SSD is the canonical, versioned JSON description of a workspace's structure, validated server-side with Pydantic and independent of how records are physically stored.

A table may carry `starters`: the ready-made reports the design chose for it (20 Dec 2026). When set, only those are made for it, and no other part of Syntropy takes it for a sales, stock or expenses table; when absent, the structure rules decide (`docs/ssd.md`).

**Required concepts** (SRS §6.1)

- `spec_version`, workspace ID, schema version number and publication status (draft, published, superseded).
- **Logical tables:** immutable ID, stable machine key (`sales`), editable display label ("Sales"), plus (new) a plain-language description and an icon name for the UI.
- **Fields:** immutable ID, machine key, display label, logical type, required/nullable, default, unique, range/length/precision, enum options, provenance metadata, plus (new) a display role (title field, money, quantity, status) used for labels, reports and insights.
- **Relationships:** immutable ID, source and target table and field, cardinality, optionality, delete policy (restrict by default), plus (new) a plain-language sentence ("Each sale belongs to one customer").
- **Logical types (initial):** `text`, `integer`, `decimal`, `boolean`, `date`, `datetime`, `enum`, `reference`. Money is `decimal` with a currency and a fixed scale.
- **Worked-out (balance) fields** (new, ADR-29): an `integer` or `decimal` field with a `balance` rule instead of typed-in values. The rule names a starting field in the same table (the stock count) and movements to add or subtract, each a quantity field in a table that links here ("stock received" adds, "quantity sold" subtracts). The value is the starting field plus added movements minus subtracted movements, counting only movement records created after the starting field was last changed. Nobody types it in: forms leave it out, imports ignore it, and it is read-only on record pages. Reports, Ask, filters, sorting, KPIs and insights read it like any other number. Stock on hand ("In stock") is the first use; the starting field is shown as "Stock count". A stock count is simply an edit to it: the edit form fills it with the current worked-out number, so saving untouched changes nothing and typing a counted number starts again from there. Imported stock counts already include sales in the same import. New builds get the field at review (listed as an assumption) when a products-like table has a stock number and a sales-like table links to it with a quantity; a stock-received table adds. Existing workspaces get it with `manage.py add_stock_tracking`, which takes the numbers already typed in as today's count.
- **Percent display** (new, 9 Dec 2026, Sola): a decimal field may have `display_format: "percent"`. Its value is stored as a fraction (0.0133) and shown as a percent (1.33%) everywhere: tables, records, reports, Ask and Home. Forms take it as a percent (1.33 or 1.33%) and store the fraction. The design sets it when a column is named as a percent (pct, percent, %) and all its values are fractions from -1 to 1. A column like 45 meaning 45% stays a plain number.
- **Record numbers** (new, ADR-30): a unique `text` field with a `generated` rule (`prefix`, `width`) whose values the server gives in order when a record is saved: TLR-001, TLR-002, and so on. Numbers count up per field in `generated_numbers` inside the saving transaction, so two people saving at once never get the same one, a failed save gives its number back, and a deleted record's number is never reused. Nobody types it in: forms leave it out and values sent for it are ignored. A record added offline gets its number when it syncs. The design adds one (listed as an assumption) only to a table where no field is unique; at review, when a unique column repeats and nothing else in the table is unique, the owner can keep every row and give each its own number instead.
- **Lines links** (new, ADR-31): a relationship with `lines: true` says the source table holds the lines of the target, like the items of a receipt. It must be many-to-one, required and `on_delete: cascade`, and point at the target's record id. The target's title (the receipt or order number) is unique. The new-record form of the target shows its lines underneath, one small form per line with "Add another" and "Remove"; the receipt saves first, then each line, and blank lines are left out. Deleting the receipt deletes its lines. Later lines are added from the receipt's page. The design marks a link as lines (listed as an assumption) when one sheet repeats a number-like receipt column across rows, the receipt is a table of its own built from that column, and the rows table also links to something else (usually the product). Imports group rows by receipt number, so a file with one row per product fills both tables. Reports and Ask reach the customer from an item through the receipt link.
- **Worked-out fields** (new, ADR-32, extends ADR-29): a field whose value comes from a rule instead of typing. There are four kinds, all built from the business's own tables, fields and links, never from business-specific words:
  - **Fill from a link**: copies a field of the linked record when the record is saved, for example the unit price from the product, or the visit fee from the service. The value is kept as it was on that day, so a later price change never moves old records or past revenue. A link can be filled in the same way, from the same kind of link on the linked record: a repayment's customer is the customer of the credit sale it pays.
  - **Choose by a condition**: picks a value or field by simple conditions (equals, one of, at least, at most, between) on fields of this record or a linked one, and conditions can be combined. For example: the wholesale price when the sales channel is a bulk channel or the quantity is at least a threshold, otherwise the retail price.
  - **Calculate in the row**: add, subtract, multiply, divide and round fields of this record or a linked one, for example line total = quantity × unit price × (1 − discount), or profit = revenue − cost. Live: worked out again whenever an input changes. Money uses decimals, never floats.
  - **Total from linked records**: sum, count, average, smallest, largest or latest of a field across the records that link here, with an optional filter, for example a product's units sold and all-time revenue, a customer's number of orders and lifetime spend, or a patient's balance owed, leaving out records whose status means cancelled or returned. Worked out in SQL when read, like ADR-29, never stored.
  - **Where rules come from**: the AI decides them for any business. When the spreadsheet has formulas, the builder reads each one as text (formulas are still never run) and the AI turns it into one of these rules. Where there are no formulas (a CSV file, a typed-in spreadsheet, and later photos of paper records once they are read), the AI reasons from the names of tables and columns and from their links, and can offer a worked-out column the sheet lacks (for example a total when there is a quantity and a price). Syntropy then tests every proposed rule on the file's rows: a rule your numbers contradict is shown at review with the rows that disagree and is never applied without the owner saying so. When every row a rule doesn't fit shares one value of another column that no other row has (every cancelled waybill owes 0), and those rows hold the same value, the rule takes that exception ("0 when Status is Cancelled") and is listed under What we assumed, where the owner can undo it; at least two such rows are needed, and when nothing (or more than one column) explains them, the owner is asked as before. Each rule is shown in plain words at review with where it came from (your formula, checked against your data, or the AI's reasoning only) for the owner to confirm or remove. A workspace built from a business description alone has no rows to test against, so its rules are marked as the AI's reasoning only, and Syntropy tests them again on the first records the business adds. A formula that fits no kind stays a typed field and is listed at review. The owner can add or change a rule later in the table's settings.
  - **Typing and changes**: forms fill these values in as the user picks the linked record and show what each was worked out from. Values that are filled in (fill from a link, choose by a condition) can be changed by people allowed to: owners and admins always, editors within a limit the owner sets (default: up to 10% from the worked-out value). A changed value is marked on the record and in Activity. Live values (calculate in the row, totals, In stock) are never typed.
  - **Stock fixes** (the ADR-29 rule is unchanged): the starting count is the field for current or on-hand stock, never a received or sold total; deliveries add the accepted quantity, not the ordered one; movements whose status means cancelled or returned don't count; imported received and sold totals become live totals. When a separate inventory table holds the stock for each product, the stock count and In stock live there, movements reach it through the product's link, and the product shows In stock through that link.
- **Unique rules from the AI** (Agreed 9 Dec 2026, Sola: database integrity first, for any kind of business): the design's unique marks are checked against the owner's file. A descriptive column whose values repeat (a place, class, role) is not unique, shown as an assumption. A column whose name reads as an identifier (code, tag, number, ID, email, phone) keeps its rule even when values repeat, and the review asks the owner (keep one per value, allow repeats, or a record number). An identifier filled on every row with no repeats is made unique. Every rule that survives is enforced by the unique-value registry.
- **Source mapping rules** linking uploaded files and columns to fields; original values and transformation records are retained.
- **Stable references:** forms, saved queries, reports and insight definitions point at field IDs, never display names.

**Versioning** (SRS §6.2)

- Published snapshots are immutable.
- AI produces drafts; the registry assigns immutable IDs and publishes validated versions.
- A change proposal names the base version it was built on; it is rejected if the base has moved.
- Approval triggers impact analysis, concurrency checks, execution, integrity verification and atomic publication where possible. Non-transactional steps need recovery procedures and state reconciliation.
- Forms, reports and saved queries are re-checked for compatibility on every new version; broken ones are flagged, never silently dropped.

**Naming rule** (carried over from the converter design): display labels can be anything the owner types; machine keys are generated as safe snake\_case identifiers, deduplicated, never reserved words, and never change after creation.

**First deliverable** (next sprint): SSD v1 as Pydantic models plus exported JSON Schema, with valid and invalid fixture tests, and a hand-written retail example (Customers, Products, Sales, with links).

## 9. Data storage, integrity and indexing

The first prototype stores business records as JSONB rows with relational link rows (ADR-08, agreed for the MVP after the Phase 2 benchmark), behind a storage adapter that can later switch to real per-tenant tables.

**JSONB-relational hybrid** (SRS §7.1). Platform metadata lives in ordinary tables. Each business record is one row in a shared `business_records` table: immutable record UUID, `workspace_id`, logical `table_id`, JSONB scalar values, version number and timestamps. Links live authoritatively in a relational `record_relationships` table. Never store a whole business database as one JSON document.

**Core entities** (SRS §7.2): organizations, memberships, workspaces, schema\_versions, logical\_tables, field\_definitions, relationship\_definitions, business\_records, record\_relationships, unique\_values (if the registry approach is chosen), source\_files, import\_jobs, import\_mappings, query\_definitions, report\_definitions, form\_definitions, schema\_change\_proposals, audit\_events. New for this design: insight\_definitions, dashboards, review\_items (uncertainties awaiting a decision), sync\_batches (offline uploads, with idempotency keys), notifications. Added with ADR-29: balance\_anchors, which record when each record's starting field (the stock count) was last set. Added with ADR-30: generated\_numbers, the last record number given per generated field. Worked-out fields are computed in SQL at read time from records and links, never stored, so they can't drift from the sales and stock records behind them.

**Integrity requirements** (SRS §7.3)

- Native primary keys for platform entities and every record.
- Workspace-scoped foreign keys; a link must be impossible across workspaces or to the wrong logical table (FK to record UUID alone is insufficient).
- App validation plus database safeguards for required fields, types, ranges, enums and cardinality.
- Uniqueness enforced under concurrent writes (scoped indexes or a unique-value registry), never check-then-insert alone. Offline sync makes this critical.
- Restrict deletion of referenced records by default; cascade or set-null only when explicitly defined.
- Every multi-record operation is transactional; JSONB values and link rows can never diverge.
- Exact decimal arithmetic and a canonical decimal serialization; no binary floats for money.
- All writes go through authorized backend services.

**Selection gate** (SRS §7.5). Before production, benchmark JSONB against physical tables on: a 10,000-row import, joins, monthly aggregation, unique-constraint races, invalid foreign keys, delete policies, concurrent writes, schema changes and 100 simulated workspaces. Correctness is pass/fail; performance and operational complexity decide between passing options. If physical tables win, schema-per-business is preferred (SRS §7.4), with DDL compiled by trusted code, never runtime Django model generation.

**Known concern** (from the SRS review): the JSONB route means re-implementing foreign keys, uniqueness and cardinality by hand. Run the benchmark early, not late, and treat it as a real decision point.

**Indexing** (SRS §7.7–7.9)

- Baseline composite B-tree on `business_records (workspace_id, table_id, id)`, plus `(workspace_id, table_id, created_at)` for chronological lists.
- Targeted expression or partial indexes on frequently filtered JSONB fields only when query plans justify them; GIN only for measured containment workloads.
- `record_relationships` indexed for both outgoing and incoming traversal, with workspace-scoped uniqueness.
- Automated Index Manager and hash partitioning by workspace are deferred until workload evidence exists.

## 10. Query, form, report and insight engines

All four engines run on SSD field IDs and deterministic backend code; the LLM only translates questions into the query AST and optionally phrases insights.

**Query engine** (SRS §9.1). A typed query AST covers tables, field IDs, filters, operators, joins along defined relationships, plus related-record checks by link or by value (ADR-33), sorting, grouping, aggregations (count, sum, avg, min, max), date bucketing (day, week, month, quarter, year), pagination and limits. The backend validates permissions, types, allowed joins and resource budgets, then compiles parameterized SQL. Reads use a read-only role and timeouts. Ask, the visual query builder, reports and insights all produce this same AST.

**Questions across tables** (ADR-33). Links are followed outward with `via` (a sale's customer, up to 2 steps). The other direction, from a record to the records that point at it, is `related`: a table plus either the link field of that table that points at the base table, or a field of that table matched by value to a field of the base table (its title by default), compared without case or extra spaces. Value matching exists because owners' files often name a client or product as text instead of a link; a name shared by several records (a company's branches) matches all of them. A related condition sits in `where` with `has` = none, any, or eq/gt/gte/lt/lte against a count (or sum, average, lowest, highest of a field) of the related records, which `where` inside `related` can narrow ("clients with no credit sales", "customers with an overdue invoice", "products sold more than 10 times this month"). A related column (`related` at the top of a list of records, sort keys r0, r1...) shows such a count or total for each record, zero when there are none. Both compile to EXISTS or scalar subqueries, never row-multiplying joins; at most 3 per query and one level deep.

**Form engine** (SRS §9.2). Each table gets a generated default create/edit form from its field definitions: typed widgets, required markers, range and enum checks, relationship selectors with search, and server validation errors. The same Zod schema is generated for the frontend so offline entry validates identically before sync. Custom form definitions (reorder, hide, defaults, sections) come later and are compatibility-checked on every schema version.

**Report engine** (SRS §9.3). A report is a saved definition: dimensions, measures, filters, grouping, visualization type and display settings, all referencing field IDs. Running one executes ordinary SQL with no LLM call. After activation the system creates starter reports from the SSD's display roles: Sales summary, Top products, Who owes you, Stock levels, Expenses (whichever the structure supports).

**Insight engine** (new, MVP). Deterministic detectors run nightly and on demand over each workspace:

- Period-over-period change in key measures (this month vs last).
- Top movers (products or customers rising or falling most).
- Thresholds: low stock (compares the worked-out "In stock" field with the reorder level, ADR-29), overdue or large debts.
- Concentration ("60% of revenue from 3 customers").
- Unusual days (Phase 7, built 21 Dec 2026): each of the last 7 finished days of sales or expenses against the same weekday over 12 weeks (median and median absolute deviation); code finds the candidates, the numbers and what was different about the day, and the AI judges whether the owner should look and writes the reason with placeholders, seeing no names or amounts (`docs/insights.md`).

Each finding stores its numbers, the query AST that produced it, and a link to the matching records. An LLM may turn it into one sentence; a check confirms the sentence contains exactly the computed numbers, otherwise a template sentence is used.

## 11. Backend and API

The backend is a modular Django + DRF monolith with Celery workers on Redis, private object storage, and workspace-scoped authorization on every endpoint.

**Suggested Django apps** (Recommended): `accounts` (users, auth), `tenancy` (organizations, workspaces, memberships, resolver, registry), `schema_registry` (SSD, versions, change proposals), `storage` (record storage adapter, links, uniqueness), `ingestion` (uploads, profiling, generation jobs, mapping, review items, imports), `ai` (provider interface, prompts, QA, Ask, phrasing, cost tracking), `query` (AST, compiler), `reporting` (reports, dashboards, insights), `forms`, `sync` (offline batches), `audit`, `notifications`.

**Endpoints.** SRS §10 paths plus the additions this design needs. Paths are proposals, not a frozen contract.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/workspaces/` | Create workspace |
| `POST /api/generation-jobs/` | Start generation |
| `GET /api/generation-jobs/{id}/` | Job status, stage, counts |
| `GET /api/workspaces/{id}/review-items/` | Uncertainties awaiting a decision (new) |
| `POST /api/workspaces/{id}/review-items/resolve/` | Batch or per-row decisions (new) |
| `POST /api/workspaces/{id}/activate/` | Activate after review (new) |
| `GET /api/workspaces/{id}/schema/` | Active schema |
| `GET/POST /api/workspaces/{id}/tables/{table_id}/records/` | Browse and create records |
| `PATCH /api/workspaces/{id}/tables/{table_id}/records/{record_id}/` | Edit record (with version for optimistic concurrency) |
| `POST /api/workspaces/{id}/sync/` | Upload an offline batch (new) |
| `POST /api/workspaces/{id}/queries/execute/` | Run a validated query AST |
| `POST /api/workspaces/{id}/ask/` | Question → AST + result, or a clarifying choice (new) |
| `GET /api/workspaces/{id}/reports/` | List reports |
| `POST /api/workspaces/{id}/reports/{report_id}/run/` | Run report |
| `GET /api/workspaces/{id}/insights/` | Current insight cards (new) |
| `GET /api/workspaces/{id}/suggestions/` | Recommendations |
| `POST /api/workspaces/{id}/changes/{change_id}/approve/` | Approve proposed change |
| `GET /api/workspaces/{id}/activity/` | Audit timeline (new) |

**API conventions**

- The workspace in a path is only a lookup; membership and permissions are checked server-side on every request (SRS §7.6).
- Mutations accept an `Idempotency-Key` header and a record `version` for optimistic concurrency; a stale version returns 409 with the current record.
- Decimals are JSON strings; dates are ISO 8601; datetimes are UTC with the workspace timezone (default Africa/Lagos) applied in the UI.
- Errors use one shape: a code, a plain-language message, and field-level details.
- drf-spectacular publishes the OpenAPI schema; the frontend generates its types from it.
- Long jobs are polled; no persistent connection required.

## 12. Frontend architecture

The frontend is a React + TypeScript single-page app built with Vite, installable as a PWA, that talks only to the DRF API and never holds database or AI-provider credentials.

| Concern | Choice | Status |
| --- | --- | --- |
| Framework | React + TypeScript + Vite | Agreed (SRS §8) |
| Routing | React Router | Recommended |
| Server state | TanStack Query (caching, retries, polling jobs) | Agreed (SRS §8) |
| Local UI state | Zustand, only for editor drafts and offline queue status | Recommended |
| Styling and components | Tailwind CSS + shadcn/ui (Radix primitives) | Tailwind agreed; shadcn recommended |
| Icons | Lucide | Recommended |
| Tables | TanStack Table, server-side sort, filter and pagination | Agreed (SRS §8) |
| Forms and validation | React Hook Form + Zod, schemas generated from the SSD | Agreed (SRS §8) |
| Charts | Recharts via shadcn chart components | Agreed (SRS §8) |
| Relationship map | React Flow | Recommended |
| Dashboard grid | react-grid-layout | Recommended (Next) |
| Offline storage and PWA | Dexie (IndexedDB) + vite-plugin-pwa (Workbox) | Recommended; see section 13 |
| API types | openapi-typescript from the drf-spectacular schema | Recommended |
| Testing | Vitest + React Testing Library; Playwright end-to-end | Recommended |

**Repository layout.** One monorepo: `backend/` (Django), `frontend/` (Vite), `docs/` (this spec, ADRs), `docker-compose.yml` for PostgreSQL and Redis locally.

**Frontend structure** (Recommended): feature folders under `src/features/` (`onboarding`, `generation`, `review`, `tables`, `records`, `forms`, `ask`, `reports`, `insights`, `suggestions`, `activity`, `settings`, `sync`), shared UI in `src/components/`, design tokens in `src/styles/tokens.css`, generated API types in `src/api/types.ts`.

**Rules**

- Money: decimal strings from the API, formatted with `Intl.NumberFormat('en-NG', {style:'currency', currency:'NGN'})`. Arithmetic on money happens on the server, never in JS floats.
- Dates shown day-first (24 Nov 2026); the workspace timezone applies.
- Auth: Django session cookie plus CSRF token, served from the same site.
- Long jobs: poll the job endpoint every few seconds; show a progress screen; survive page reloads.
- Tenancy: the workspace slug in the URL is for routing only; the client never decides access.
- Accessibility: keyboard navigation, visible focus, labels on every input, WCAG AA contrast, reduced-motion respected.
- Performance: route-level code splitting; tables virtualize long pages; mobile entry screens stay light for low-end Android phones.

## 13. Offline data entry (MVP)

Staff can create and edit records through forms with no connection; changes queue on the device and sync safely when the connection returns (ADR-19, FR-20).

**What works offline**

- Opening the app (PWA shell cached by a service worker) and staying signed in.
- Creating and editing records through forms, with the same validation as online (Zod schemas generated from the SSD).
- Picking linked records (customers, products) from a locally cached list, and creating a new linked record inline (for example a new customer while recording a sale).
- Viewing recently opened tables and records, and the local queue of pending changes.

**What needs a connection:** imports and AI generation, Ask, running reports and insights, approving suggestions, member management, deleting records. These show a clear "Needs a connection" state rather than failing.

**How sync works** (Recommended, ADR-27)

1. Each workspace's active SSD, forms and reference lists (names and IDs of customers, products, enum options) are cached in IndexedDB (Dexie) after login and refreshed when online.
2. A new record gets a client-generated UUID (UUIDv7) so links between offline-created records work before sync.
3. Every change becomes a queued operation with an idempotency key, the base record version (for edits) and the schema version it was made against.
4. On reconnect (and periodically), the queue uploads as a batch to `POST /sync/`. The server validates each operation fully, applies it transactionally, and returns per-operation results. Retries never duplicate (idempotency keys).
5. Results: **applied** (removed from queue), **conflict** (record changed on the server since; the user sees both versions and chooses; Agreed 26 Nov 2026), **rejected** (for example a duplicate unique value or a deleted linked record; the user fixes and resubmits), **schema changed** (the form is re-validated against the new version).

**UX**

- A small status pill in the top bar: Online, Offline (3 waiting), Syncing, or Needs attention.
- Offline-created records show a "Not synced yet" badge until confirmed.
- A "Waiting to sync" screen lists queued changes, with retry and edit.
- No silent data loss: nothing leaves the queue until the server confirms it.

**Security:** cached data is limited to what the user's role allows; logging out clears the local cache and queue (with a warning if anything is unsynced); the cache is per user and per workspace.

**Risk to watch:** offline entry adds real complexity (conflicts, uniqueness, schema changes mid-queue). Build it on the Phase 3 forms, with adversarial tests: the same record edited on two devices, a duplicate unique value created offline on two devices, a linked record deleted while a sale referencing it waits in a queue.

## 14. Product identity and visual language

Syntropy is the calm organizer: clean, light and trustworthy. The colour direction is **Midnight Navy & Champagne, with Teal Intelligence** (ADR-28).

**Colour principles** (Agreed, 26 November 2026)

1. Navy establishes trust. It is the dominant brand colour.
2. Gold establishes distinction. It is used sparingly.
3. Teal establishes intelligence. It identifies analytical and AI-related interactions.
4. White establishes clarity. The actual workspace stays predominantly light.
5. Typography establishes hierarchy. Avoid unnecessary decoration.
6. Data establishes the interface. Tables, records, charts and forms are first-class citizens.
7. Transparency establishes trust. AI-generated suggestions, extracted facts and verified records must look different.

**Personality.** It takes a messy pile and hands back something tidy. Reassuring, plain-spoken, competent. It never makes an owner feel stupid.

**Voice rules**

- Plain business words by default: "Each sale belongs to one customer," not "Sales has a many-to-one FK to Customers." Database terms appear only with the technical toggle on.
- Every message says what happened, what it means, and what to do next.
- No blame: "We couldn't read 3 amounts," not "Invalid input."
- Honest uncertainty: "We're not sure whether 03/04 means 3 April or 4 March."
- Local by default: ₦ first, day-first dates, Nigerian names in examples and empty states.
- Sentence case everywhere; buttons are verbs ("Build my workspace", "Approve change").
- Anything AI-made carries a sparkle marker and the word "Suggested"; values read from a file say "Extracted"; values a person confirmed say "Verified" (see provenance styles below).

**Colour tokens** (light theme; dark tokens defined, shipped later). Light values Agreed on 26 November 2026. Success and Warning sit close to AI teal and Gold; they stay as they are for now and are revisited once real screens exist.

| Token | Hex | Use |
| --- | --- | --- |
| Primary (navy) | #1D3A6B | Buttons, links, selection, focus ring, active nav |
| Primary hover | #142B52 | Hover and pressed states |
| Primary soft | #E9EEF6 | Selected rows, soft highlights, Verified badge background |
| Brand (midnight navy) | #0B1A33 | App chrome: sidebar, top bar, logo, sign-in panel |
| Gold | #B8913A | Sparing accent fills, icons and rules (never body text on white; 5.9:1 on Brand) |
| Gold text | #86672A | Gold wording on light backgrounds |
| Champagne | #F5EEDC | Soft gold background for rare highlights (plan badge, milestone) |
| Champagne on brand | #E8D7A8 | Text and the wordmark on Brand |
| AI teal | #0E7C6B | Only AI and analytical content: suggestions, extracted values, Ask interpretations, insights |
| AI soft | #E6F4F1 | Background of Suggested badges and cards |
| Ink | #0F1B2D | Primary text |
| Text secondary | #526077 | Supporting text |
| Text muted | #667186 | Placeholders, captions |
| Canvas | #F7F8FA | App background |
| Surface | #FFFFFF | Cards, tables, dialogs |
| Border | #E3E7ED | Hairlines and dividers |
| Success | #1F9D55 | Good, reconciled, synced |
| Success text | #1A8146 | Success wording (the brighter green is for fills and icons) |
| Warning | #D99A0B | Needs check, medium confidence |
| Warning text | #936807 | Warning wording (the bright amber is for fills and icons) |
| Danger | #D23434 | Errors, low confidence, blocked |

Contrast: every text use meets WCAG AA (4.5:1) on Surface and Canvas; `frontend/src/styles/tokens.test.ts` checks this. Use Success, Warning and Gold for fills and icons, and their text tokens for words. Teal is no longer an action colour: a teal button means "this is AI or analysis", so ordinary actions stay navy. Status colours always come with an icon and a word, so they are not confused with AI teal or brand gold.

**Provenance styles** (Agreed principle; styling Recommended). Three states must never look alike, and each differs by fill, border, icon and word, not colour alone:

| State | Meaning | Badge | Value in a table cell |
| --- | --- | --- | --- |
| Suggested | AI made it; nobody has accepted it yet | AI soft fill, dashed AI teal border, sparkle icon, "Suggested" | AI soft background with a dashed teal underline |
| Extracted | Read from an uploaded file or image; not yet checked | No fill, solid AI teal border, scan icon, "Extracted", source on hover | Dotted teal underline, source on hover |
| Verified | Entered or confirmed by a person, or reconciled | Primary soft fill, navy text, check-badge icon, "Verified" | Plain ink; the badge appears only where provenance matters |

**Chart palette** (categorical, in order): navy #1D3A6B, sky #4A9BE8, gold #E0B04A, crimson #B23A48, purple #7E57C2, slate #8A96A8. Teal is excluded so charts never look like AI suggestions. Checked with simulated protanopia, deuteranopia and tritanopia (smallest difference between any two colours: ΔE 14 under deuteranopia). Gold, sky and slate are lighter than 3:1 on white, so bars and lines carry labels or a darker outline.

**Typography.** Inter for all UI, with tabular figures for numbers and money. JetBrains Mono only in technical mode (keys, IDs, query plans). Scale 12 / 14 / 16 / 20 / 24 / 30 px; tables and dense screens at 14px, reading screens at 16px; weights 400, 500, 600.

**Iconography.** Lucide at 16 and 20px, 1.5px stroke. Each logical table gets an icon chosen by the AI from a curated set (users for Customers, package for Products, receipt for Sales), editable by the owner.

**Spacing and shape.** 4px base unit with an 8px rhythm. Radius 8px for controls, 12px for cards, 16px for dialogs. Borders separate; shadows are barely there. Tables offer comfortable and compact density.

**Motion.** 150–200ms ease-out, `prefers-reduced-motion` respected. One brand moment: on the generation screen, scattered dots settle into a neat grid.

**Illustration.** Minimal and geometric, no cartoon people. Empty states explain what to do next.

**Logo** (Open): a concept of scattered dots resolving into an ordered grid, matching the generation animation. Not yet designed.

## 15. Information architecture

Users belong to organizations, each organization has workspaces (one in the MVP), and a fixed sidebar of nine destinations organizes everything inside a workspace (ADR-16).

**Hierarchy:** User → Organization → Workspace → tables, records, forms, reports, insights. The data model supports several workspaces per organization; the MVP UI shows one, so the workspace switcher stays simple.

**App shell**

- **Left sidebar** (collapsible to icons) with the navigation below.
- **Top bar:** workspace switcher, global search (⌘K / Ctrl+K), the Ask box, "+ New" quick-add, sync status pill, notifications, help, avatar.
- **Mobile:** bottom tab bar with Home, Tables, a large + (new record), Reports and More. Ask is reachable from Home and More.

**Navigation**

| Group | Item | Replaces (SRS §8) | Holds |
| --- | --- | --- | --- |
| — | Home | Overview/Dashboard | KPIs, insight cards, quick actions, needs-attention list |
| Your data | Tables | Tables | Every table with icon and count; Structure view (relationship map) |
| Your data | Forms | Forms | Default and custom entry forms; shareable form links for staff |
| Understand | Ask | Queries | Natural-language questions and the visual query builder |
| Understand | Reports | Reports | Saved reports, starter reports, custom dashboards |
| Improve | Suggestions | AI Suggestions | AI-proposed structure changes, data fixes, report ideas (badge count) |
| Bottom | Imports | (new) | Upload history, add more files, generation job status |
| Bottom | Activity | Activity | Audit timeline of imports, edits, approvals, versions |
| Bottom | Settings | Settings | See below |

**Command palette** (⌘K): jump to any table, record or report; run actions such as "New sale" or "Record payment"; search records by their title field.

**URLs:** `/w/:workspaceSlug/home`, `/w/:slug/tables/:tableKey`, `/w/:slug/tables/:tableKey/:recordId`, `/w/:slug/forms/:formId`, `/w/:slug/ask`, `/w/:slug/reports/:reportId`, `/w/:slug/suggestions/:id`, `/w/:slug/imports/:jobId`, `/w/:slug/activity`, `/w/:slug/settings/:section`. The slug routes; the server authorizes. Every workspace has a slug of its own, deleted ones included: a second business with the same name gets "-2", then "-3".

**Settings**

- **Workspace:** name, logo, currency, timezone (default Africa/Lagos), date format, financial-year start.
- **Business profile:** the description the AI uses; editable any time.
- **Members and roles:** invite by email, assign role, remove.
- **Structure history:** schema versions with what changed and who approved.
- **Data and privacy:** retention, export all data, delete workspace, AI data-sharing consent.
- **AI usage:** this month's generation and Ask usage against the quota.
- **Billing:** later.
- **Personal preferences:** technical toggle, table density, theme, notification choices.

**Role-based visibility.** Hide what a role can't do rather than showing disabled buttons: viewers see no edit or + New; only owners see Approve on suggestions; members and billing appear only to those who manage them.

## 16. Onboarding experience

Onboarding is five saved steps from sign-up to "Build my workspace", with a progress bar and the option to stop and resume at any step.

1. **Create account.** Email and password, or Google sign-in (Open). Verify email. Ask only for name; phone optional.
2. **Your business.** Business name; type as tappable chips (retail shop, restaurant, pharmacy, fashion, wholesale, services, other); rough size (just me, 2–5, 6–20, 20+); currency (₦ default). This creates the organization and workspace.
3. **Describe it.** A free-text box with guiding prompts: what do you sell, who buys, do customers pay later, do you track stock or expenses, do you have suppliers? Quick chips help people who don't like typing ("I sell on credit", "I track stock", "I pay suppliers"). A line explains why: this helps Syntropy understand your records.
4. **Add your records.**
   - Drag in CSV or XLSX files (multiple allowed; size and type limits enforced).
   - Each file gets a card: sheets, row and column counts, a 5-row preview, and an include/exclude toggle per sheet.
   - Deterministic checks flag obvious problems immediately: empty sheet, header not on row 1, file too large, unreadable file.
   - **"I don't have files yet"** builds the structure from the description alone, with empty tables ready for entry.
   - A **"Ledger photo — coming soon"** card signals the roadmap.
5. **Review and start.** A summary of the business, files and description. A plain-language consent note says what goes to the AI provider (column profiles and sample rows, not the whole dataset), referencing the Nigeria Data Protection Act. Then **Build my workspace** starts the generation job and moves to the generation screen.

**After activation:** a short three-point tour (Home, Tables, Ask), an invite-your-team prompt, and a suggestion to install the app on the phone for offline entry.

**Returning users** land on Home of their last workspace. An unfinished onboarding resumes at the saved step.

## 17. AI generation and review experience

Generation runs without interruptions; afterward the owner reviews only what is material, then activates (ADR-14, ADR-17).

**Generation screen.** Five stages, each with a live count, and the dots-to-grid animation:

| Stage shown to the user | Pipeline step (section 7) | Example message |
| --- | --- | --- |
| Reading your files | Parsing and profiling | Read 1,240 rows from 3 files |
| Understanding your business | LLM schema proposal | Found customers, products and sales |
| Checking the design | SSD validation + independent QA | Checked 4 tables and 3 links |
| Matching your records | Mapping and reconciliation | Matched 1,231 of 1,240 rows |
| Ready for your review | Review items collected | 9 things need your decision |

- "You can leave this page; we'll let you know when it's ready." Then an in-app notification and an email.
- Each stage has its own failure message with **Try again**. If the AI abstains or QA rejects the proposal: "We need a bit more information," with a link back to the description step, never a dead end.

**Review screen: "Here's your workspace."** Four sections:

1. **Summary.** How Syntropy understood the business ("A fashion retailer that sells to customers on credit"); tables found with record counts; the reconciliation check ("1,240 rows in your files → 1,240 records", "Sales total ₦18.4m matches your file"). Mismatches show in amber with the exact difference.
2. **Structure.** One card per table in plain sentences ("Customers — 152 people. A customer can have many sales.") plus the relationship map. Technical mode adds fields, types, keys, cardinality and delete policies. Owners can rename tables and fields, change a type within the allowed list, mark fields required, edit dropdown options and reject a link. Every edit is re-validated by the backend.
3. **Things to check.** Grouped by type with counts. Each group offers one batch decision plus per-row overrides, and every item links to its source file and row:
   - Ambiguous dates ("Does 03/04/2024 mean 3 April or 4 March?"), answered once per column.
   - Possible duplicates ("Mr Ade" vs "Adebayo O."): merge or keep separate.
   - Unreadable values ("paid half", "₦1.2k?").
   - Missing required values, values outside known options, orphaned links.
4. **What we assumed.** Lower-risk choices made automatically, each with Undo.

**The review rule** (ADR-17)

| Must decide (blocks activation) | Auto-apply, listed under "What we assumed" |
| --- | --- |
| Anything that changes a value's meaning: dates, amounts | Type choices (text vs number) when the data is consistent |
| Merging records into one | Label cleanup and machine-key naming |
| Reconciliation mismatches in counts or totals | Dropping fully empty rows and columns |
| QA flags below the confidence threshold | Trimming whitespace, normalizing case of enum values |

The exact confidence threshold is Open. Phase 4 starts strict at 0.8 (`AI_REVIEW_CONFIDENCE_THRESHOLD`): a proposal or QA confidence below it makes the design itself a must-decide item. Loosen it with evidence from the evaluation set.

**Activate.** Only the owner or an admin presses **Activate workspace**. The import runs transactionally, and they land on Home with starter reports and first insights already there.

**Uncertainty after activation.** Records imported with an unresolved flag carry a **Needs check** badge; every table has a Needs check filter, and Home shows the count under "Needs your attention."

**Confidence display.** Words (High, Medium, Low) in green, amber or red; the percentage appears only in technical mode.

## 18. Business workspace

The workspace is where owners and staff spend their days: Home for the picture, Tables and Forms for the records, Activity for the history.

**Home**

- Greeting with the business name and today's date.
- KPI row chosen from the structure (revenue this month, sales count, money owed to you, low-stock items), each with a comparison to the previous period.
- Insight cards (section 19).
- Quick actions generated from the structure ("New sale", "Record payment", "Add product").
- **Needs your attention:** records flagged Needs check, pending suggestions, failed imports, unsynced offline changes.
- Recent activity.

**Tables index.** A card per table with its icon, plain description, record count and last update, plus a **Structure** view: the relationship map (React Flow) with plain-language link sentences, and fields and keys in technical mode.

**Table view**

- Toolbar: search, filter chips (a visual builder producing the query AST), sort, column visibility, density, export, + New.
- Typed cells: money right-aligned with tabular figures and ₦; dates as "24 Nov 2026"; booleans and enums as coloured pills; links as clickable chips showing the linked record's title.
- Inline editing with validation; bulk select for export (bulk edit later).
- Server-side pagination; Needs check filter; offline-created records badged until synced.
- Mobile collapses to a card list with the title field and two key values.

**Record page**

- Fields grouped into sections; edit in place or via the form.
- Linked records with totals ("12 sales · ₦486,000 · ₦120,000 owed") and a shortcut to add one ("New sale for Adaeze").
- The record's own history from the audit log, and its provenance ("Imported from sales.xlsx, row 214").
- Flags and their resolution.

**Deleting with links.** Restrict by default (SRS §7.3): "You can't delete Adaeze Okafor: 12 sales belong to her." Offer alternatives (archive, or reassign if the structure allows) instead of a raw error.

**Forms**

- A default form per table, mobile-first: large touch targets, numeric keypad for amounts, date pickers that default to today, friendly validation.
- Link fields search as you type and can **create a new linked record inline** (a new customer while recording a sale).
- Works offline (section 13).
- Editors can be given a direct link to a single form.
- Custom forms (reorder, hide, defaults, sections) come later.

**Activity.** A filterable timeline of imports, record edits, approvals, schema versions and sync conflicts, with who did what and when.

**Business information.** The business profile and description live in Settings and stay editable; the AI uses the latest version for suggestions and Ask.

## 19. Insights and intelligence

Insights are a first-class area: Ask, starter reports and insight cards ship in the MVP; custom dashboards, anomalies and schema suggestions follow.

**Ask** (MVP, ADR-18)

- A question box on the Ask page and in the top bar, with example questions generated from the user's own tables ("Which products sold best in May?", "Who owes me the most?").
- The answer shows an **interpretation strip** of editable chips (table, measure, filter, grouping, period), so the owner sees exactly what was computed and can adjust it without retyping. Chips use AI teal.
- Then the auto-chosen chart and the result table, with **Save as report** and **Pin to Home**.
- Ambiguous questions get a choice after asking ("Sales amount or number of sales?").
- Unanswerable questions get an honest reply: "You don't track expenses yet." This can link to a suggestion to add them.
- Technical mode shows the query AST.
- The **visual query builder** (table → filters → group by → measure → chart) sits on the same page for users who prefer clicking, and is what the chips edit.
- Questions across tables (ADR-33): Ask sees each table's incoming links and can answer "which clients never used credit?", "customers with more than 3 orders" or "each client with their total owed"; these show as chips such as "No credit sales" and "Show number of credit sales".
- Safety: only the SSD (names and types) goes to the LLM, not record values; the AST is validated and budgeted before running (section 10).

**Reports** (MVP: starter reports; Next: export and custom)

- After activation, 2–4 starter reports appear, based on the structure: Sales summary, Top products, Who owes you, Stock levels, Expenses.
- A report page has a date range, compare-to-previous-period toggle, KPI summary, charts and a drill-down table: clicking a bar or point opens the matching records.
- Exports: CSV and PDF (FR-19, Next).
- A saved report runs as plain SQL with no new LLM call.
- Advanced reports (Phase 7, built 21 Dec 2026, `docs/reports.md`): worked-out measures (arithmetic over a summary's own measures, such as profit or share paid, worked out by the database at every grouping and in the totals; dividing by zero gives no value); cross-tables (two groupings, one down and one across, with row and column totals worked out by the database rather than added up on screen, so averages are right); and reports by email (owners and admins ask for a report every morning, Monday or 1st, for the period just ended, with totals, the first 20 rows and every row as a CSV file).

**Dashboards.** Home is the default dashboard in the MVP. Custom dashboards with pinned charts on a drag-and-drop grid come Next (FR-24). A global date range applies across a dashboard.

**Chart rules**

- Time series as lines (or areas for a single cumulative measure).
- Categories as horizontal bars, sorted largest first.
- Shares as bars; a donut only with 5 slices or fewer.
- Money axes abbreviated (₦1.2m); full values in tooltips.
- Empty states explain what data is missing and how to add it.

**Insight cards** (MVP basic set, FR-21)

- MVP detectors: period-over-period change, top movers, debtors (who owes, how long), low stock, revenue concentration.
- Phase 7: unusual days and the weekly email digest (built; `docs/insights.md`).
- Each card: one sentence, the key number, a small sparkline or bar when useful, **Why am I seeing this?**, and a link to the records behind it. Owners can dismiss or snooze a card.
- Numbers always come from the backend (ADR-23).

**Suggestions** (Next, FR-15 to FR-17)

- A feed of cards. Each has a title, plain explanation, **evidence** ("42 sales notes mention a delivery fee"), **impact preview** (new field, affected forms and reports, "existing records stay unchanged"), risk level, and Approve, Decline or Later.
- Approve opens a before/after view; status moves Pending → Applying → Applied or Failed, all logged in Activity.
- Additive changes only at first; owner approval only; technical mode shows the raw change operations.
- Phase 7 restructuring (built 21 Dec 2026): rename a table or field, retire a field, change a type, move fields to a linked table, split fields into a new table. Each is checked against every record first and refused with examples when the data doesn't allow it (nothing rounded, guessed or dropped), keeps the values it takes out or replaces, needs the owner's approval, and can be undone. A nightly check suggests moving a field that is the same on every record of the same linked record (`docs/suggestions.md`).
- The same feed carries data-quality fixes and report ideas, filterable by type.

**Data-quality panel** (Next, FR-23): missing values, duplicates, orphaned links and flagged records per table, each with a fix action.

## 20. Security, privacy and reliability

Tenant isolation, least privilege and honest data handling are non-negotiable, because Syntropy stores other businesses' financial records.

**Tenant isolation** (SRS §7.6, §11)

- Request path: authentication → workspace membership and permission check → Tenant/Workspace Resolver → Workspace Registry and active schema → Storage or Query Engine → workspace-scoped operation.
- Every CRUD, query, report, dashboard, export, sync and background job carries an authorized workspace context; jobs revalidate it rather than trusting client values.
- Consider PostgreSQL Row-Level Security as defence in depth, with tests proving pooled connections never leak tenant context.

**Access and secrets.** Least-privilege database roles, a read-only role for queries, separate migration credentials, secrets only in environment variables or a secret manager, never in code, chat or screenshots.

**Uploads.** Private storage, type and size validation, scanning where appropriate, defined retention and deletion. Spreadsheet cells are untrusted: formula-like values (starting with =, +, -, @) are stored as text and neutralized on export to prevent CSV injection.

**AI data handling**

- Send the provider the minimum: column profiles and representative samples for generation; schema names and types only for Ask.
- Record consent at onboarding; document the provider's data-processing terms and residency.
- Name the **Nigeria Data Protection Act (NDPA) 2023** in the privacy notice and data-processing records.
- Treat uploaded text and OCR output as untrusted (the owner's own description is followed for the design, s.7): defend against prompt injection, validate every model output against a schema, never execute model output.

**Audit.** Imports, edits, approvals, schema migrations, sync conflicts and sensitive report access are logged.

**Limits.** Rate-limit generation, Ask and query execution; enforce workspace quotas, pagination, timeouts and query budgets; track AI cost per workspace.

**Reliability.** Back up the database and files, and test restores before allowing risky migrations. Generation, import and sync are retry-safe and idempotent: a worker retry never duplicates records.

**Offline-specific.** Local caches hold only role-permitted data, are cleared on logout, and are scoped per user and workspace (section 13).

## 21. Quality, testing and acceptance criteria

The MVP is done when one clear demo works end to end and the integrity gates below pass; an evaluation set of messy spreadsheets measures the AI.

**MVP demo target** (Recommended; the SRS review asked for a one-line definition of done): a Lagos shop owner uploads a messy sales spreadsheet and describes the business, gets a correct Customers / Products / Sales structure with reconciled totals, resolves a handful of review items, records a sale offline on a phone that syncs later, asks "who owes me the most?" and gets the right answer, and sees a starter sales report on Home.

**Acceptance gates** (SRS §12, plus additions)

- **Integrity:** invalid references, duplicate constrained values, wrong types and cross-tenant access are rejected, including concurrent attempts.
- **Fidelity:** imported counts and key totals reconcile with the source, or discrepancies are shown.
- **Adaptation:** additive changes preserve existing records and safely update or flag dependent forms and reports.
- **Usability:** a non-technical user creates, browses and edits records without seeing SQL or JSON.
- **Query safety:** no unrestricted SQL, unbounded scans or unauthorized joins, including through Ask.
- **Offline (new):** no queued change is lost or duplicated; conflicts and rejections are surfaced; the adversarial cases in section 13 pass.
- **Insights (new):** every number on an insight card matches a direct query of the same data.
- **Observability:** every generation, sync and migration has traceable status, errors and audit events.
- **Performance:** JSONB vs physical-table benchmark done; query plans confirm workspace/table-scoped indexes are used.

**Evaluation set** (Recommended; the strongest quality signal and a strong portfolio piece): 5–10 deliberately messy sample spreadsheets (denormalized sales sheet, ambiguous dates, mixed money formats, duplicate customer names, headers off row 1, totals rows inside data), each with a hand-built correct SSD, mapping and totals. Score every prompt or model change against it: table and field match, relationship match, reconciliation accuracy, number of review items raised. Add an Ask set too: 30–50 questions with known correct answers.

**Testing layers.** pytest for backend units and integrity tests (including concurrency); contract tests for the API against the OpenAPI schema; Vitest + React Testing Library for components; Playwright for the demo journey, including offline mode. CI runs on every push.

## 22. Implementation roadmap

The MVP is Phases 0–5, with offline entry built into Phase 3, operations (scheduling, email, monitoring) as Phase 3.5, and Ask into Phase 5; each phase ends at an exit gate.

**The MVP ends at Phase 5, with Ask and offline entry included**

| Phase | Focus | Exit gate |
| --- | --- | --- |
| 0 Foundation | Repo, Compose, CI | All checks green |
| 1 Schema registry | Pydantic SSD, versions | Retail SSD valid |
| 2 Storage | JSONB records, links | Benchmark done |
| 3 Workspace UI | Tables, forms, offline | Sync tests pass |
| 3.5 Operations | Scheduling, email, monitoring | Scheduled job, email and error tracking verified |
| 4 AI generation | Profile, propose, QA | Eval set scored |
| 5 Business MVP | Ask, reports, insights | Demo target passes (**MVP complete**) |
| 6 AI adaptation | Suggestions, approvals; exports, dashboards | A suggestion approved on a live workspace leaves records, forms and reports working (**passed 21 Dec 2026**) |
| 7 Expanded inputs | Handwritten ledgers; anomalies, digests | After the MVP |

*Roadmap · 8 phases, MVP after Phase 5. (Diagram redrawn as a table from the Claude Doc for the repo copy.)*

Work runs left to right and then down to the next row; nothing in a phase starts before the previous gate passes. Changes from the SRS: offline entry joins Phase 3, Phase 3.5 (operations) is new, and Ask moves from Phase 7 into Phase 5.

**Deliverables per phase**

- **Phase 0 — Foundation:** monorepo, Docker Compose (PostgreSQL, Redis, MinIO), Django + DRF, React + Vite, CI, test harness, design tokens.
- **Phase 1 — Schema registry:** Pydantic SSD v1 with JSON Schema; versioned registry with immutable snapshots; workspace, membership and resolver; the hand-written retail SSD passes validation.
- **Phase 2 — Storage:** JSONB records, scoped relationships, uniqueness, transactions and adversarial integrity tests; the JSONB vs physical-table benchmark, with a decision recorded in ADR-08/09.
- **Phase 3 — Workspace UI:** SSD-driven table, record page, generated form and filter builder; app shell and navigation; PWA shell, IndexedDB cache, sync queue and the sync endpoint, with the adversarial offline tests.
- **Phase 3.5 — Operations** (added 26 November 2026). It comes before AI generation because onboarding needs verification and "workspace ready" emails, and long AI jobs need monitoring from the start.
  - **Scheduling:** Celery Beat with database-stored schedules (django-celery-beat recommended). Every scheduled job carries and revalidates its workspace context. First jobs: a nightly insight-refresh slot (filled in Phase 5), clean-up of expired uploads and abandoned onboarding drafts, and retries for stuck sync batches.
  - **Email:** a transactional email provider behind one sending interface (provider Open, section 23). Templates for email verification, password reset, member invites and "workspace ready". Mailpit in Docker Compose for local testing. Sending runs as Celery jobs with retries; failures and bounces are logged.
  - **Monitoring:** error tracking for backend, workers and frontend (Sentry recommended), tagged with workspace and job IDs, with no record values in error reports. Structured JSON logs. Health checks for web, workers, Redis and PostgreSQL. Alerts when jobs fail repeatedly.
  - **Exit gate:** a scheduled job runs and logs; a verification email arrives in Mailpit and through the real provider in a test; a deliberate error appears in error tracking with its workspace tag.
- **Phase 4 — AI generation:** onboarding flow; upload and profiling; provider interface; schema proposal and independent QA; mapping, reconciliation and review items; the generation and review screens; the evaluation set and its scores.
- **Phase 5 — Business MVP:** activation and transactional import; starter reports and Home dashboard; insight detectors and cards; Ask with the interpretation strip and query builder; saved reports; roles; quotas and cost tracking; deployment hardening. Exit gate: the demo target in section 21.
- **Phase 6 — AI adaptation:** suggestions feed, impact previews, approvals, additive migrations, versioning and audit; CSV/PDF exports; custom dashboards; data-quality panel. Built 20 Dec 2026 in six steps (PRs 54 to 59): exports (owner and admin only); the approval engine (typed changes, impact preview, a new structure version, undo, Activity audit); inconsistencies and the data-quality panel; nightly arrangement suggestions as data grows (choices, links, fields from notes, counts written in text, weekly AI ideas); report and Ask ideas; custom dashboards. Exit gate passed 21 Dec 2026 on Sola's PC: one suggestion approved on a live workspace, with records, forms and reports still working.
- **Phase 7 — Expanded inputs and intelligence:** handwritten ledgers, anomaly detection and weekly digests, advanced reports, schema restructuring.

## 23. Open decisions and risks

The storage benchmark and the AI provider check are the two open items that block real progress; the biggest product risk is scope.

**Open decisions** (SRS §14, updated)

| Item | Question / next action | Needed by |
| --- | --- | --- |
| Storage | Benchmark run 24 Nov 2026: both designs pass correctness; physical is 2–9x faster on reports; JSONB agreed for the MVP with database type checks (`docs/storage-decision.md`) | Phase 2 (done) |
| Relationship representation | Done: one link row per source record and relationship, partial unique index for one_to_one, composite (workspace, table, record) foreign keys, RESTRICT in the database | Phase 2 (done) |
| Unique constraints | Done: unique-value registry with a unique index and INSERT … ON CONFLICT claims; text ignores case and extra spaces | Phase 2 (done) |
| AI provider | Gemini agreed for the early MVP (ADR-11); prices and data-use terms checked 29 Nov 2026 (section 7). Still open: confirm the generateContent JSON-schema field against the live API at the Phase 4 gate, Nigeria data residency, rate limits on the chosen billing tier, and a fallback model | Phase 4 gate, then Phase 5 |
| Review confidence threshold | Starts at 0.8 (strict); adjust with the evaluation set's scores | Phase 4 (start), revisit with real use |
| Workspace permissions | Per-table access for editors and viewers Agreed 8 Dec 2026 and built in Phase 5 (section 5). Still open: confirm the rest of the matrix; report and form sharing rules | Phase 5 |
| Offline conflict policy | Agreed 26 Nov 2026: the user chooses when an offline edit conflicts (both versions shown); deletes are never queued offline and always need a connection | Phase 3 (done) |
| Google sign-in | Agreed 8 Dec 2026: in the MVP. Built in Phase 5 (`docs/google-sign-in.md`); turns on when the owner's Google OAuth client is in `.env` | Phase 5 |
| Logo and final brand | Teal is agreed "for now"; design the logo mark | Before public launch |
| Pricing | Free trial, workspace quotas, per-import AI budget, paid tiers in naira | Before public launch |
| Handwriting | Acceptable extraction accuracy and human verification process | Phase 7 |
| Data governance | Agreed 9 Dec 2026: retention, deletion, export, backup and incident procedures in `docs/data-governance.md`. Still open: a Nigerian data-protection lawyer's check | Phase 5 (done); lawyer before public launch |
| Metrics | Agreed 9 Dec 2026: p95 latency, import throughput, reliability and AI spend targets in `docs/metrics.md`; measure them against real use | Phase 5 (done) |
| Operations providers | Email: Resend, chosen by Sola 29 Nov 2026 (Agreed), sent through django-anymail so it can be swapped. Error tracking: Sentry (Recommended), built in and confirmed at the Phase 3.5 exit gate | Phase 3.5 |
| Hosting | Sola chose 9 Dec 2026 to decide later: the app is ready for any host (one production image, `docs/deployment.md`). Still open: the production host for web, workers, PostgreSQL and Redis, and S3 or a compatible service replacing MinIO | Before going live |

**Risks** (from the SRS review on 23 October 2026; still relevant)

- **Scope vs capacity.** This is a startup-sized build for one student alongside coursework and a job. Pulling Ask and offline entry into the MVP makes it bigger. Mitigation: hold the demo target in section 21 as the definition of done and treat everything else as a bonus.
- **Developer mental model vs owner mental model.** Owners think "what did I sell, who owes me, what's running low," not tables and relationships. Mitigation: owner language by default (ADR-21), starter reports and insights on day one, and talking to real SME owners before launch.
- **Approval only means something if the approver understands it.** Mitigation: plain-language impact previews, evidence on every suggestion, additive-only changes first.
- **The trust bar is high.** Wrong totals cost owners real money. Mitigation: deterministic reconciliation, the evaluation set, and backend-computed numbers everywhere.
- **AI cost vs willingness to pay.** Token costs are in dollars; SME budgets are in naira. Mitigation: send profiles and samples, not whole files; cache; set per-workspace budgets; measure cost per import early.
- **JSONB re-implements database features by hand.** Mitigation: run the benchmark early and be willing to switch to schema-per-tenant.
- **Daily use matters more than the first import.** Mitigation: offline mobile entry, quick actions and insights on Home.
- **Differentiation.** For paper-based SMEs, ledger capture is the strongest differentiator but is scheduled last. Revisit its timing after the MVP.

## 24. Immediate next sprint and working agreements

The first sprint builds the deterministic foundation (repo, SSD, registry, one dynamic table); no AI until that works.

**Next sprint** (SRS §15, updated)

- [ ] Create the Syntropy GitHub repository under SolaCU-tech and the Syntropy Claude Project; put this document in the Project files and at `docs/syntropy-spec.md`.
- [ ] Initialize `backend/` (Django + DRF) and `frontend/` (React + Vite + TypeScript + Tailwind + shadcn/ui), plus PostgreSQL and Redis via Docker Compose.
- [ ] Set up CI (lint, type-check, tests) and drf-spectacular + openapi-typescript.
- [ ] Implement SSD v1 as Pydantic models and JSON Schema; write valid and invalid fixture tests.
- [ ] Create Organization, Membership, Workspace and SchemaVersion models with immutable published snapshots and the workspace resolver.
- [ ] Seed a manual retail example: Customers, Products, Sales, with links.
- [ ] Read-only schema endpoint and a React dynamic table prototype driven by the SSD, using the design tokens in section 14.
- [ ] Only then: the JSONB write path and integrity tests; Gemini after the deterministic foundation works.

**Working agreements for the Claude Project**

- **Builder:** Sola, a Computer Science undergraduate at Covenant University working toward backend development (Python, Django, Java, React) and later AI/ML. Explain decisions precisely and answer the specific question asked; Java and Django comparisons help.
- **Environment:** Windows machine. Code lives in one persistent local folder with git intact, committed and pushed to GitHub as it's built. Copy changed files into that folder rather than re-extracting ZIPs over it (a lesson from an earlier project that lost its `.git` folder).
- **Branches:** `dev` for work, `main` for stable; deploy from `main` once hosting exists.
- **Secrets:** never paste or screenshot real passwords, API keys or connection strings into chat. Use `.env` files that are git-ignored, with a committed `.env.example`.
- **Changes to this document:** when a decision changes, update the decision register (section 4) with the new status rather than letting chats drift. Superseded decisions stay listed.
- **Build order:** follow the roadmap phases and their exit gates; don't start AI work before Phase 3 passes.

### Engineering conventions

Defaults for decisions the spec hadn't made, added 26 November 2026. All are Recommended. Phases 0–2 are already built, so **where the repo already does something different, the repo wins**: update this table to match it rather than changing working code.

| Area | Convention | Status |
| --- | --- | --- |
| Language versions | Python 3.12 and the current Node LTS, pinned in `.python-version` and `.node-version`; CI uses the same files | Recommended |
| Python packaging | `pyproject.toml` with a lockfile (uv recommended) | Recommended |
| Python quality | ruff for linting and formatting; pytest; pre-commit hooks run ruff before each commit | Recommended |
| Frontend quality | ESLint + Prettier; TypeScript strict mode; `tsc --noEmit` in CI | Recommended |
| CI | GitHub Actions: backend lint and tests, frontend lint, type-check and tests, OpenAPI types up to date | Recommended |
| Auth library | django-allauth in headless mode for sign-up, email verification, password reset and later Google sign-in, on the session-cookie setup (ADR-24) | Recommended |
| File parsing | openpyxl (read-only mode) for XLSX; Python's csv module with encoding and delimiter detection; values stay strings until profiling types them; pandas or polars only if profiling needs them | Recommended |
| Pagination | Cursor pagination for record lists (stable while records are added, including by sync); page numbers for short lists | Recommended |
| API versioning | No version prefix until there is a public API; the generated OpenAPI types keep frontend and backend in step | Recommended |
| Currency | One currency per workspace in the MVP (₦ default), stored on the workspace; multi-currency later | Recommended |
| Removing records | Archive (hidden from lists, kept for history and reports) is the default; hard delete only for records nothing links to | Recommended |
| Language | English only in the MVP, with UI strings written through an i18n layer (react-i18next, Django gettext) so Pidgin or Yoruba can follow | Recommended |
| Browser support | Latest two versions of Chrome, Edge, Firefox and Safari; Chrome on low-end Android phones is a test target | Recommended |

Scheduling, email and monitoring are planned as Phase 3.5 (section 22). Hosting stays Open (section 23).

## 25. Glossary

| Term | Meaning |
| --- | --- |
| Workspace | One business's isolated space: its structure, records, forms, reports and members |
| Organization | The account that owns workspaces and billing |
| SSD | Syntropy Schema Definition: the versioned JSON spec of a workspace's tables, fields and relationships |
| Logical table | A table as the user sees it (Customers), independent of physical storage |
| Machine key | A stable, safe identifier (`customer_name`) generated from a display label; never changes |
| Review item | An uncertainty from generation that awaits the owner's decision |
| Must decide | A review item that blocks activation (ADR-17) |
| Reconciliation | Checking that imported counts and totals match the source files |
| Query AST | The typed, validated query structure that Ask, the builder, reports and insights all produce |
| Insight card | A short finding computed by a backend detector, optionally phrased by an LLM |
| Suggestion | An AI-proposed change (structure, data fix or report) that needs approval |
| Change operation | A constrained, validated step such as `add_nullable_field` |
| Technical toggle | Per-user setting that shows database terms, types, keys and query plans |
| Sync batch | A group of offline changes uploaded together with idempotency keys |
| Provenance | The link from a record or value back to its source file and row |
| Abstain | The AI's allowed answer when it isn't confident: flag, don't guess |
