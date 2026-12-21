# Advanced reports (Phase 7, step 6)

Reports are saved queries (`apps/reports`, query language in `apps/query/spec.py`). Phase 7
adds three things. None of them calls the AI: the numbers come from the database (ADR-23).

## Worked-out measures

A summary can carry up to 4 `calcs`, each arithmetic over its own measures:

```json
{"table": "tbl_sales",
 "group_by": [{"field": "fld_sale_date", "bucket": "month"}],
 "measures": [{"agg": "sum", "field": "fld_sale_total_amount"},
              {"agg": "sum", "field": "fld_sale_amount_paid"}],
 "calcs": [{"label": "Still owed", "format": "money",
            "expr": {"op": "-", "left": {"measure": 0}, "right": {"measure": 1}}},
           {"label": "Share paid", "format": "percent",
            "expr": {"op": "/", "left": {"measure": 1}, "right": {"measure": 0}}}]}
```

A term is `{"measure": i}`, `{"number": "100"}` or another expression (3 deep at most). The
compiler puts the measures' own SQL into the expression, so a worked-out measure is right at
every grouping and in the totals (an average price is total amount over total quantity, not
the average of row prices). Dividing by zero gives no value. Calcs come back as columns
`c0`, `c1`... of type `money`, `percent` (a fraction, shown as a percent) or `decimal`, and
can be sorted by. The report builder has a "Worked-out measures" box for one-step ones (a
measure or number, plus/minus/times/divided by, a measure or number).

## Cross-tables

A report with chart `pivot` and exactly two groupings shows the first grouping down and the
second across, with one measure in the cells (a picker when there are several). Running it
also returns `margins`: the same measures grouped by each grouping alone, plus the usual
totals, so row and column totals come from the database. It runs with the 1,000-row limit;
the screen shows the first 12 columns, and the CSV export has everything.

## Reports by email

On a report's page owners and admins (the roles that can export) pick "Email me this report":
every morning for yesterday, every Monday for last week, or on the 1st for last month. An
hourly job ("Report emails (hourly check)") sends what is due from `DIGEST_HOUR` in the
workspace's time zone, once per period (`ReportSchedule.last_sent_for`). The email has the
report's totals, the first 20 rows and every row as a CSV attachment. A member who stops
being an owner or admin gets nothing more. Each person sets their own; `PUT
.../reports/<id>/schedule/` with `{"frequency": "weekly"}` or `null`.
