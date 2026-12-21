# Data governance

Status: **Agreed** (drafted 9 Dec 2026 for Phase 5 step 7; Sola approved it 9 Dec 2026). Nothing here is legal advice: have a Nigerian data-protection lawyer check it before
public launch.

Syntropy keeps other businesses' records. For those records, the business (workspace owner) is
the data controller and Syntropy is the processor. For accounts (names, emails, sign-ins),
Syntropy is the controller. The privacy notice names the Nigeria Data Protection Act (NDPA) 2023.

## What we keep, and for how long

| Data | Kept | Then |
| --- | --- | --- |
| Business records, links, structure versions | While the workspace exists | Deleted with the workspace (below) |
| Uploaded spreadsheets (source files) | 30 days after the workspace is activated; 30 days after upload if it never is | Deleted by the nightly clean-up. The imported records stay |
| Onboarding drafts never activated | 30 days after the last change | Deleted with their uploads |
| Activity (audit events) | 2 years | Deleted, oldest first |
| Email delivery logs | 90 days (built) | Deleted |
| Ask questions (for report ideas) | 90 days (built) | Deleted |
| Values a restructuring took out or replaced (retired, moved or split fields, values before a type change) | With the change, while the workspace exists, so undo can put them back | Deleted with the workspace |
| Sign-in sessions | Until they expire (built) | Deleted |
| AI usage rows (tokens, cost) | 2 years, for billing questions | Deleted |
| Database backups | 14 days (`BACKUP_KEEP_DAYS`, built) | Deleted, newest always kept |
| Error reports (Sentry) | Sentry's plan default (30 to 90 days) | Deleted by Sentry |

What goes to the AI provider (Gemini): column profiles and up to a few sample rows during setup;
only the structure (table and field names) for Ask; and, at most once a week for the
Suggestions feed, the structure plus the phrases that recur in notes fields with their counts
(never whole records; off with `ARRANGE_AI=false`); and, for unusual days, the table, field
and choice labels with ratios and shares (never names or amounts; off with `ANOMALY_AI=false`);
and photos of ledger pages someone adds, with the workspace's structure, read twice
(`docs/ledgers.md`). The photos are kept like uploaded files and deleted with the workspace.
Use a paid Gemini key before real customer
data, because free-tier prompts are used by Google.

## Deleting

- **A record:** removed at once. Its Activity line stays, with the record's name, until Activity
  expires.
- **A member leaving:** access ends at once. Records they made stay with the workspace.
- **A workspace (owner only):** archived at once, so nobody can open it. Purged 30 days later,
  including uploads and Activity. Backups that still hold it age out within 14 days after that.
  The 30 days let an owner undo a mistake. Built: Settings > Delete business (the owner types
  the name to confirm); "Recently deleted" in the business switcher and on the new-business page
  restores it; the nightly clean-up purges it (`apps/tenancy/deletion.py`,
  `WORKSPACE_PURGE_DAYS`).
- **An account:** the person can delete it. Workspaces they own must be handed over or deleted
  first.

## Export

- An owner or admin can export any table as CSV (FR-19, planned for the next phase). Cells that
  start with `=`, `+`, `-` or `@` are neutralised against spreadsheet formula injection.
- On request, we send an owner a full export of their workspace within 30 days.

## Incidents

1. Contain it, and keep the logs.
2. Write it in the incident log: what, when found, which workspaces, what data, what was done.
3. If personal data was exposed and it's likely to harm people, tell the affected workspace owners
   without delay, and the Nigeria Data Protection Commission within 72 hours of finding it
   (NDPA s.40). Owners decide what to tell their own customers; we help.
4. Afterwards, fix the cause and add a test or check so it can't happen the same way again.

Restoring from a backup is described in `docs/deployment.md`.

## What's built and what's next

Built: email log and session clean-up, nightly backups with a restore check, tenant isolation,
per-table access, Activity. Waiting for this page to be Agreed: upload and draft expiry, Activity
and AI usage expiry, workspace archive and purge, account deletion. CSV export is in the next phase.
