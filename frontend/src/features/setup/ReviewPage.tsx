import { AlertTriangle, CheckCircle2, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Navigate } from 'react-router'

import { errorMessage, isActive, useLatestJob, useReview, type Reconciliation } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, PageHeader } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { formatMoney } from '@/lib/format'

import { Assumptions, Checks } from './Checks'
import { canSetUp, plural } from './labels'
import { Structure } from './Structure'

/** "Here's your workspace": summary, structure, things to check, what we assumed (spec section 17). */
export function ReviewPage() {
  const { workspace } = useWorkspace()
  const job = useLatestJob(workspace.id, { poll: false })
  const ready = job.data?.status === 'ready'
  const review = useReview(workspace.id, ready && canSetUp(workspace.role))
  const [technical, setTechnical] = useState(false)
  const base = `/w/${workspace.slug}`

  if (!canSetUp(workspace.role)) {
    return <EmptyState title="Only the owner can review this">Ask the owner of {workspace.name} to review and start the workspace.</EmptyState>
  }
  if (job.isPending || (ready && review.isPending)) {
    return (
      <div className="flex items-center gap-2 py-12 text-text-secondary">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" /> Loading…
      </div>
    )
  }
  if (!job.data) return <Navigate to={`${base}/setup`} replace />
  if (isActive(job.data) || !ready) return <Navigate to={`${base}/building`} replace />
  if (review.error || !review.data) return <EmptyState title="We couldn't load your review">{errorMessage(review.error)}</EmptyState>

  const data = review.data
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Here's your workspace"
        description="Check how we organised your records. Nothing is saved to your tables until you activate."
        actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-primary" checked={technical} onChange={(e) => setTechnical(e.target.checked)} />
            Show technical details
          </label>
        }
      />

      <section aria-labelledby="summary-heading" className="flex flex-col gap-3">
        <h2 id="summary-heading" className="text-lg font-semibold">
          Summary
        </h2>
        {data.summary && <p className="text-lg">{data.summary}</p>}
        <p className="text-text-secondary">{data.tables.map((t) => `${t.label} (${t.records.toLocaleString('en-NG')})`).join(' · ')}</p>
        {data.reconciliation.length > 0 && (
          <Card className="p-4">
            <ul className="flex flex-col gap-2">
              {data.reconciliation.map((r, i) => (
                <ReconciliationRow key={i} entry={r} currency={workspace.currency} />
              ))}
            </ul>
          </Card>
        )}
      </section>

      <section aria-labelledby="structure-heading" className="flex flex-col gap-3">
        <h2 id="structure-heading" className="text-lg font-semibold">
          Structure
        </h2>
        <Structure ws={workspace.id} review={data} technical={technical} />
      </section>

      <section aria-labelledby="checks-heading" className="flex flex-col gap-3">
        <h2 id="checks-heading" className="text-lg font-semibold">
          Things to check {data.must_decide > 0 && <span className="text-warning-text">({data.must_decide})</span>}
        </h2>
        <Checks ws={workspace.id} groups={data.groups} />
      </section>

      <section aria-labelledby="assumed-heading" className="flex flex-col gap-3">
        <h2 id="assumed-heading" className="text-lg font-semibold">
          What we assumed
        </h2>
        <Assumptions ws={workspace.id} items={data.assumptions} />
      </section>

      <Card className="sticky bottom-20 flex flex-wrap items-center gap-3 p-4 md:bottom-4">
        <p className="flex-1">
          {data.must_decide > 0
            ? `${plural(data.must_decide, 'thing')} still need${data.must_decide === 1 ? 's' : ''} your decision before you can start.`
            : 'Everything is checked. Activating your workspace and bringing in your records arrives in the next update.'}
        </p>
        <Button size="lg" disabled title="Activation arrives in the next update">
          Activate workspace
        </Button>
        {technical && <p className="w-full text-xs text-text-muted">AI cost for this build: ${Number(data.cost_usd).toFixed(4)}</p>}
      </Card>
    </div>
  )
}

function ReconciliationRow({ entry, currency }: { entry: Reconciliation; currency: string }) {
  const money = (v: unknown) => formatMoney(String(v), entry.currency || currency)
  const ok = entry.matches || entry.accepted
  let text: string
  if (entry.kind === 'count') {
    text = `${plural(Number(entry.source), 'row')} in ${entry.file} → ${plural(Number(entry.imported), 'record')} in ${entry.label}`
    if (entry.skipped_by_owner) text += ` (${entry.skipped_by_owner} skipped by you)`
  } else {
    text = entry.matches
      ? `${entry.label} total ${money(entry.imported)} matches your file`
      : `${entry.label} total ${money(entry.imported)}, but your file adds up to ${money(entry.source)}. Difference: ${money(entry.difference ?? '0')}`
    if (entry.file_total && entry.file_total_matches === false) text += `. The total row in your file says ${money(entry.file_total)}`
    if (entry.corrected_by_owner) text += ` (${plural(entry.corrected_by_owner, 'value')} you corrected)`
  }
  return (
    <li className={`flex items-start gap-2 ${ok ? '' : 'text-warning-text'}`}>
      {ok ? (
        <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
      ) : (
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      )}
      <span>{text}</span>
    </li>
  )
}
