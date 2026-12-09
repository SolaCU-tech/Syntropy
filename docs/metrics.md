# Metrics and targets

Status: **Recommended** (drafted 9 Dec 2026 for Phase 5 step 7). It becomes Agreed when Sola
confirms it. Targets are for a typical shop (up to 10,000 sales) on the MVP host, measured at the
server unless a line says otherwise. Revisit them after a month of real use.

| Area | Target (p95 unless noted) | Measured so far |
| --- | --- | --- |
| Table pages, record open and save | under 300 ms | about 4 ms for a create or edit (storage benchmark, 10,000 sales) |
| Report and query runs | under 1 s | 3 to 24 ms for the three main reports (storage benchmark) |
| Ask, question to answer | under 10 s | 3 to 10 s for most questions; 3 took 40 to 67 s (Gemini eval, 8 Dec 2026, before the output-budget fix) |
| Home on a mid-range phone over 3G (first load / repeat) | under 5 s / under 2 s | not measured yet |
| Import of a 5,000-row spreadsheet after approval | under 60 s | not measured yet |
| Building a structure from upload to review | under 3 min | not measured yet |
| Offline changes lost or duplicated | 0 (hard rule) | 0 in the offline test journeys |
| Uptime of the web app | 99.5% a month (about 3.6 hours down) | hosting not chosen |
| Background job failures that need a person | under 1% of jobs | alerting built (Phase 3.5) |
| Backups | nightly; a restore check passes every month | built; checked in CI |
| AI cost per workspace | setup under $0.50; Ask under $0.01 a question; $2 workspace budget | about $0.04 a setup case (Gemini eval, 8 Dec 2026); under $0.01 a question (Ask eval, retries included) |
| Ask accuracy | 90% or more of the Ask eval set, when not rate-limited | 11 of 11 answered questions correct (8 Dec 2026) |

Re-open ADR-09 (physical tables) if report runs for real workspaces miss their target
(`docs/storage-decision.md`).

## How we measure

- Request duration is in every request's log line (`duration_ms`). Sentry's performance sampling
  (10% in production) gives p95 by endpoint.
- AI cost and calls are in Settings, AI usage, and in the `AIUsage` table.
- Ask accuracy: `python manage.py run_ask_eval --save` after any prompt or model change.
