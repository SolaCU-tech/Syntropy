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
| Unusual days (Phase 7) | One of the last 7 finished days is far from the usual for sales or expenses, and the AI judges it worth a look | The day's total against the usual, the reason, 28 days of daily totals |

## Unusual days (Phase 7, step 1)

`backend/apps/insights/anomalies.py`. Code finds the candidates and every number; the AI
judges them and says why.

- **The usual:** the same weekday over the previous 12 weeks (all days when there are fewer
  than 6 of that weekday), by median and median absolute deviation, so one earlier spike
  doesn't hide the next. A business must have records on at least 70% of those days: one
  that records a few times a week has no "usual day".
- **Unusual:** at least 3.5 deviations and 80% above the usual; or at least 2.5 deviations
  and 65% below it; or no records at all on a day that almost always has some. Today is never
  judged, because it isn't over. Cancelled or returned records don't count.
- **What was different** (worked out by code): the number of records against the usual, the
  largest single record's share of the day, a customer, product or choice (status, payment
  method) that made up far more of the day than usual, earlier days that were just as
  unusual (and whether they all fell at a month end), and the weekday and day of the month.
- **The AI's judgement** (one call a night, only when there are new candidates; at most 5):
  whether the owner should look, and a one-sentence reason written with `{placeholders}`.
  It sees labels, ratios and shares, never names or amounts. A sentence that names a value
  it wasn't offered, repeats one, misses `{day}` or writes a digit is replaced by code's own
  sentence. Judgements are kept (`AnomalyReview`) and only asked again when the day's numbers
  change. Without the AI (`ANOMALY_AI=false`, no quota, an error) every candidate is shown
  with code's sentence.
- **Checked by:** `apps/insights/tests/test_anomalies.py` (planted spikes and empty days found
  with numbers equal to direct queries; no alarms on 13 weeks of ordinary trading, steady
  growth or 12 other random shops; a month-end rush found with the evidence to call it
  ordinary) and the golden workbooks (no unusual day on any day of any case).

Each card stores its numbers, the query AST behind the headline number, a link to the
matching records, a small chart and a "Why am I seeing this?" explanation.

## Weekly digest (Phase 7, step 2)

`backend/apps/notifications/digest.py`. On Monday from 07:00 in the workspace's time zone
(`DIGEST_HOUR`), an hourly check (`syntropy.digest.send_due`) emails last week (Monday to
Sunday) to each owner and admin who hasn't turned it off in **Settings > Email**:

- sales (and expenses, when there are any) against the week before, with how many records;
- unusual days from that week that haven't been dismissed;
- who owes you, with the three biggest debts;
- what's running low, naming up to three;
- how many suggestions are waiting for approval.

Every number comes from the same queries as Home; no AI is involved. A week with nothing to
say sends nothing, and `DigestLog` makes sure a week is sent once. To see it now:
`python manage.py send_digest "<business name>"` (it arrives in Mailpit locally).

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
