# Insights and the Home KPI row (Phase 5, step 4)

Spec sections 10, 18 and 19; ADR-23 (numbers come from the backend).

## Detectors

`backend/apps/insights/detectors.py`. Each detector runs ordinary queries through the query
engine (`apps/query`), so every number on a card can be checked with a direct query. Tables
and fields are recognised from the structure the same way as the starter reports.

| Detector | Shows when | Card |
|---|---|---|
| Period change | This month so far vs the same days last month moves 10% or more (first week of a month: last month vs the month before) | Total, change, sparkline of 6 months |
| Top movers | A product or customer's last 30 days vs the 30 before moves 25% or more and by at least 5% of the period's total | Biggest riser and faller per link |
| Debtors | Any sale is unpaid or part paid | Total owed, how many owe, the biggest debtor, the oldest unpaid sale |
| Low stock | Items at or below their reorder level (or out of stock when there's no reorder level) | Count and the item with least left |
| Concentration | The top 3 customers bring in 50% or more of the last 90 days (5 customers or more) | Share and names |

Each card stores its numbers, the query AST behind the headline number, a link to the
matching records, a small chart and a "Why am I seeing this?" explanation.

## Refresh, dismiss, snooze

- Nightly: the existing Celery Beat slot `syntropy.insights.refresh_all` queues
  `syntropy.insights.refresh_workspace` per active workspace.
- On activation: the first refresh runs straight after the import, so Home has cards.
- On demand: **Check now** on Home (`POST /insights/refresh/`).
- A card is keyed by what it found (for example the month, or the set of low items), so a
  dismissal sticks while the finding holds. Snooze hides a card for 1, 7 or 30 days. Owners,
  admins and editors can dismiss or snooze; viewers can read.

## Optional AI phrasing

Off unless `INSIGHT_PHRASING=true`. The model gets only the template sentence with
`{placeholders}` and the kind of value each holds: no names, no amounts. Its sentence is used
only if it keeps every placeholder exactly once and adds no digits; otherwise the template
sentence is shown.

## API

- `GET /api/workspaces/{id}/insights/`: visible cards, most useful first.
- `POST /api/workspaces/{id}/insights/refresh/`
- `POST /api/workspaces/{id}/insights/{card}/dismiss/`, `.../snooze/` with `{"days": 1|7|30}`
- `GET /api/workspaces/{id}/kpis/`: the Home KPI row (sales and number of sales with their
  comparison, owed to you, running low), each with a link to its records.
