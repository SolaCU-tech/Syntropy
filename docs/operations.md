# Operations (Phase 3.5)

Scheduling, email and monitoring, built before AI generation because onboarding needs
verification and "workspace ready" emails, and long AI jobs need monitoring from the start
(spec section 22, Phase 3.5).

## Scheduled jobs

Celery Beat runs with django-celery-beat's database scheduler, so schedules can be listed,
paused and re-timed in Django admin (Periodic tasks) without a deploy. `migrate` creates the
standard ones (also `python manage.py setup_schedules`) and never overwrites a schedule someone
changed.

| Schedule (UTC) | Job | What it does |
| --- | --- | --- |
| Every minute | `syntropy.ops.heartbeat` | Records a timestamp; proves scheduler, Redis and a worker all work. The readiness check reads it. |
| Every 15 minutes | `syntropy.sync.watch_batches` | Summarises recent sync outcomes; warns when rejections spike. |
| 01:00 (02:00 Lagos) | `syntropy.insights.refresh_all` | Queues one `refresh_workspace` job per active workspace. The slot Phase 5 fills with insight detectors. |
| 01:30 | `syntropy.ops.cleanup` | Deletes expired sessions and email logs older than 90 days. Phase 4 adds expired uploads and abandoned onboarding drafts here. |

**Workspace context.** A job that acts on one workspace is declared with
`@workspace_job("name")` (`apps/ops/jobs.py`). It's queued with only the workspace ID; when it
runs it looks the workspace up again, skips it (with a log line) if it was deleted or archived,
and binds the ID to the job's logs and error reports.

**"Retries for stuck sync batches".** The spec lists this as a first job. With the Phase 3
design a batch can't get stuck on the server: each operation and its idempotency record commit
in one transaction inside the request, so an operation either happened (a retry replays its
stored outcome) or didn't (the device retries it, with back-off). Retrying lives in the
device's queue; the server job watches for trouble instead.

## Email

One sending interface, `apps.notifications.email`:

```python
send_email("workspace_ready", user.email, {...}, workspace=ws, user=user)
send_workspace_ready(user=..., workspace=..., workspace_url=...)
send_member_invite(to=..., workspace=..., invited_by=..., accept_url=...)
```

It renders `templates/email/<name>/{subject.txt, body.txt, body.html}`, writes an `EmailLog`
row (template, recipient, status, provider message ID, attempts, error, never the body, which
can hold one-time links) and, after the transaction commits, queues
`syntropy.email.deliver`. That job retries with back-off (30 s, 1, 2, 4, 8 minutes) and then
marks the email failed, which also counts towards job alerts. If Redis is down, the email is
sent right away in the request instead of being lost.

| `EMAIL_PROVIDER` | Where email goes |
| --- | --- |
| `smtp` (default) | Mailpit from `docker compose up -d`: http://localhost:8025 |
| `resend` | Resend, through django-anymail. Needs `RESEND_API_KEY` and a verified sending domain in `DEFAULT_FROM_EMAIL`. |
| `console` | Printed by the worker; handy without Docker. |

Bounces and complaints: point a Resend webhook at `https://<host>/anymail/resend/tracking/`
and put its signing secret in `RESEND_SIGNING_SECRET`; the `EmailLog` status updates and a
warning is logged.

Sign-up, email verification and password reset use django-allauth in headless mode at
`/api/allauth/browser/v1/` (same session cookie and CSRF token as the rest of the API). Its
emails go through the same interface with Syntropy's templates (`apps/accounts/adapter.py`).
Accounts made by sign-up must verify their email before signing in; accounts with no email
record (createsuperuser, `seed_demo`) are exempt.

## Monitoring

**Error tracking (Sentry).** Off unless `SENTRY_DSN` (backend and workers) or
`VITE_SENTRY_DSN` (the app, at build time) is set. Errors carry `workspace_id`, `request_id`,
`job_id` and `job_name` tags. Record values never leave the server: no request bodies,
cookies, query strings, user details, local variables or task arguments (`apps/ops/monitoring.py`,
`frontend/src/lib/monitoring.ts`, both with tests). The app loads Sentry as a separate chunk
only when a DSN is set.

**Logs.** One JSON object per line on stdout (`LOG_FORMAT=text` for a readable terminal), with
`request_id`, `workspace_id`, `job_id` and `job_name` where they apply. Every request logs
method, path (no query string), status and duration, and returns `X-Request-ID`. Celery's own
log lines have job arguments and results removed. Write messages about what happened, never
the records themselves.

**Health.** `GET /api/health/` is liveness (the API and PostgreSQL). `GET /api/health/ready/`
reports PostgreSQL, Redis and workers (from the heartbeat; `stale` after three missed
minutes). It's 503 only when the database is down.

**Alerts.** When one job fails `OPS_ALERT_FAILURES` times (3) within
`OPS_ALERT_WINDOW_SECONDS` (15 minutes), one alert goes out: an error log line, a Sentry
message (set up a Sentry alert rule on `alert:job_failing_repeatedly` to be emailed or paged)
and a plain email to `OPS_ALERT_EMAILS`, sent directly so it arrives even when the queue is
the problem.

## Checking the exit gate

With the stack running (PostgreSQL, Redis, Mailpit, Django, a worker and the scheduler):

```powershell
cd backend
python manage.py ops_check jobs                         # waits for the heartbeat job
python manage.py ops_check email you@example.com        # then look in http://localhost:8025
# In backend/.env: EMAIL_PROVIDER=resend, RESEND_API_KEY=..., DEFAULT_FROM_EMAIL=...
python manage.py ops_check email you@example.com        # arrives in your real inbox
# In backend/.env: SENTRY_DSN=...
python manage.py ops_check error --workspace ades-provisions-example
```

CI checks the Mailpit path on every push (`test_verification_email_arrives_in_mailpit`).
The Resend path also has an opt-in test: set `RESEND_API_KEY` and `LIVE_EMAIL_TO` and run
`pytest apps/notifications/tests/test_live_delivery.py`.
