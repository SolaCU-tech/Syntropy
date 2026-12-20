# Deployment

Syntropy is ready for any host that can run a Docker image and offers PostgreSQL, Redis and
S3-compatible storage. The host is still open (Sola chose "decide later", 9 Dec 2026). This page
says what any host needs, so picking one is a matter of filling these in.

## What runs

One image, built from the repository root:

```
docker build -f backend/Dockerfile.prod -t syntropy .
```

It holds Django and the built React app. The app and the API share one origin, so the session
cookie and CSRF token work without CORS (ADR-24). The same image runs four ways:

| Process | Command | Notes |
| --- | --- | --- |
| Web | the image's default (gunicorn on `$PORT`, default 8000) | `WEB_CONCURRENCY` sets the worker count (default 2) |
| Worker | `celery -A config worker --loglevel=info` | Imports, AI builds, email, insight refresh, backups |
| Scheduler | `celery -A config beat --loglevel=info` | Exactly one. Schedules live in the database (`/admin`, Periodic tasks) |
| Release | `python manage.py migrate` | Before each new version goes live. Also creates the standard schedules |

On a small plan the worker can run the scheduler too: `celery -A config worker -B --loglevel=info`.
Only do this with a single worker.

Health checks: `/api/health/` (liveness, no HTTPS redirect) and `/api/health/ready/` (database,
Redis, and the scheduler's heartbeat).

## What it needs

- **PostgreSQL 16 or newer.** The app's database user must be able to `CREATE ROLE`, at least once,
  so the `syntropy_query` read-only role can be made (query migration 0001). If it can't, the
  migration logs a notice. Queries then run under the app's own user, and the statement timeout
  and EXPLAIN budget still apply. Most managed Postgres admin users can create roles.
- **Redis** (or a Redis-compatible service such as Valkey) for Celery and the cache.
- **S3-compatible storage**: one private bucket for uploads, and optionally a second one for
  backups (`BACKUP_BUCKET`).
- **HTTPS** from the host's proxy. Django trusts `X-Forwarded-Proto` and redirects plain HTTP.

## Environment

Set these on the host. Never commit them. `.env.example` lists every setting with its local
default.

| Setting | Production value |
| --- | --- |
| `DJANGO_DEBUG` | `false` (the image sets it) |
| `DJANGO_SECRET_KEY` | a long random string (`python -c "import secrets; print(secrets.token_urlsafe(50))"`) |
| `DJANGO_ALLOWED_HOSTS` | your domain, e.g. `app.example.com` |
| `CSRF_TRUSTED_ORIGINS` | `https://app.example.com` |
| `FRONTEND_URL` | `https://app.example.com` (links in emails) |
| `DATABASE_URL` | from the host; add `?sslmode=require` if it asks for TLS |
| `REDIS_URL` | from the host (`rediss://` for TLS) |
| `UPLOAD_STORAGE` | `s3` |
| `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` | the storage service's values |
| `BACKUP_BUCKET`, `BACKUP_KEEP_DAYS` | optional: a separate bucket; days to keep (default 14) |
| `PG_BIN_DIR` | optional: folder with pg_dump/pg_restore of the server's major version, if the ones on PATH differ (the production image already has the right ones) |
| `EMAIL_PROVIDER`, `RESEND_API_KEY`, `DEFAULT_FROM_EMAIL` | `resend`, the key, `Syntropy <hello@your-domain>` |
| `SENTRY_DSN`, `SENTRY_ENVIRONMENT` | from Sentry; `production` |
| `AI_PROVIDER`, `GEMINI_API_KEY` | `gemini` and a **paid** key (free-tier prompts are used by Google) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | optional; see `docs/google-sign-in.md`. Add `https://app.example.com/api/accounts/google/login/callback/` to the client's redirect URIs |
| `SECURE_HSTS_SECONDS` | default 30 days; raise to a year once HTTPS is settled |

## Email on your own domain

Resend's `onboarding@resend.dev` only sends to your own address. Before inviting anyone:

1. In Resend, add your domain (or a subdomain such as `mail.example.com`) under Domains.
2. Add the DNS records Resend shows (SPF, DKIM, and the suggested DMARC) at your domain registrar.
3. Wait for "Verified", then set `DEFAULT_FROM_EMAIL=Syntropy <hello@mail.example.com>`.
4. Point a Resend webhook at `https://app.example.com/anymail/resend/tracking/` and set
   `RESEND_SIGNING_SECRET` (see `docs/operations.md`).
5. Check with `python manage.py ops_check email you@example.com`.

## Backups and the restore check

- Every night at 00:30 UTC (01:30 in Lagos) the worker runs `pg_dump` and stores
  `backups/syntropy-<date>.dump` with a `.json` of row counts. Dumps older than
  `BACKUP_KEEP_DAYS` are removed, but the newest is always kept.
- `python manage.py backup_db` makes one now.
- `python manage.py restore_check` restores the newest dump into a scratch database
  (`syntropy_restore_check`) on the same server, compares the row counts of users, workspaces,
  memberships, structures, records, links and Activity with those saved at backup time, then
  drops the scratch database. Live data isn't touched. Run it after the first deploy and then
  monthly, and keep the output.
- The database user needs `CREATEDB` for the restore check. If the host doesn't allow it, restore
  into a database created in the host's console with `pg_restore --no-owner --dbname=...`.
- Host backups (snapshots or point-in-time recovery) are extra protection, not a replacement:
  ours are in a format any PostgreSQL can read, so they also let you move hosts.

### Restoring for real

1. Stop the web, worker and scheduler.
2. Download the dump you want from the backups bucket.
3. `pg_restore --clean --if-exists --no-owner --dbname="$DATABASE_URL" syntropy-<date>.dump`
4. `python manage.py migrate` (no-op if the versions match), then start everything again.
5. Note the incident in the log described in `docs/data-governance.md`.

## One-off steps after upgrading

- **Worked-out stock (ADR-29, December 2026).** Workspaces built before this change keep a typed-in stock number. Run `python manage.py add_stock_tracking` once after `migrate`: each workspace whose structure has a stock number and sales linked to its products gets a worked-out "In stock" field, as a new structure version. The stock numbers already typed in are taken as today's count, so earlier sales don't come off them again, and the Stock levels report moves to the new field. Running it again changes nothing. `seed_demo` and `seed_retail_example` do this for the example workspace by themselves.

## Before going live

- `python manage.py check --deploy` shows only the two HSTS subdomain/preload notes, which are
  expected until the domain is settled.
- `python manage.py ops_check jobs`, `ops_check email you@example.com` and `ops_check error --workspace <slug>` pass on the host.
- `backup_db` and `restore_check` pass.
- The demo journey (spec section 21) works on a phone over the real domain.
