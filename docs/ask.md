# Ask (Phase 5, step 5)

Spec sections 10 and 19, ADR-18. A plain-English question becomes a query AST; the query
engine checks and runs it like any report.

## How it works

1. `POST /api/workspaces/{id}/ask/` with `{"question": "..."}`.
2. `apps/ai/ask.py` sends the model the **structure only** (table and field names, types,
   choices and links; no records) plus today's date. The model answers in a flat JSON
   contract: an answer, a clarifying choice (2 to 4 rephrased questions), or "can't answer"
   with what isn't tracked.
   When a question about sales doesn't say money or how many ("Which customer bought the
   most?"), Ask doesn't stop to ask: it answers with both, the money total first and then the
   number of sales (or the quantity, for questions about products), ranked by money. Sola chose
   this after the first Gemini run (8 Dec 2026), where these questions came back as
   clarifying choices.
3. Trusted code turns the answer into the query AST and compiles it. If the checker refuses
   it, the model gets one retry with the reason; after that Ask says so and points to the
   query builder.
4. The answer comes back with the query, so the page shows the **interpretation strip**
   (chips in AI teal), the chart and table, **Save as report**, **Pin to Home** and, in
   technical mode, the query itself. Removing a chip or using the **query builder** reruns
   the edited query through `POST /query/`, with no AI call.

The model is `AI_ASK_MODEL` (defaults to the proposal model). Every call is recorded in
AI usage and counts against the workspace's AI budget. Example questions under the box come
from the workspace's own tables, without AI (`GET /ask/examples/`).

## Evaluation set (36 questions)

`apps/ai/evaluation/ask_eval.py`: a fixed synthetic shop (8 customers, 6 products, half a
year of sales, "today" = 20 June 2025) and 36 questions, each with a gold query or the
outcome it should get (4 are things the shop doesn't track). An answer is correct when every
column of the gold answer appears in the model's answer with the same rows (top-N questions
compare the first rows in order). The shop is loaded in a transaction that is rolled back.

Run it on your PC (backend folder, venv active, Postgres up):

```
python manage.py run_ask_eval --provider gold
python manage.py run_ask_eval --save
```

The first checks our own code (always 100%); the second scores Gemini and writes
`docs/eval/ask-<date>-gemini.md`. The questions are synthetic, so the free tier is fine.
