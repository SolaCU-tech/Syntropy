import { useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'

import { keys } from '@/api/hooks'
import { errorMessage, isActivating, isActive, setupKeys, useActivate, useLatestJob, useReview, type GenerationJob, type Review, type Reconciliation } from '@/api/setup'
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
  const job = useLatestJob(workspace.id)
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

      <ActivateCard job={job.data} review={data} technical={technical} />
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

/** Activate workspace (spec section 17): owner or admin only, once nothing needs a decision. */
function ActivateCard({ job, review, technical }: { job: GenerationJob; review: Review; technical: boolean }) {
  const { workspace } = useWorkspace()
  const activate = useActivate(workspace.id)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const busy = activate.isPending || isActivating(job)
  const done = job.activation_status === 'done'

  // Once the records are in, reload the workspace (it now has a published structure) and go Home.
  useEffect(() => {
    if (!done) return
    void (async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.workspaces }),
        queryClient.invalidateQueries({ queryKey: keys.schema(workspace.id) }),
        queryClient.invalidateQueries({ queryKey: keys.tables(workspace.id) }),
      ])
      navigate(`/w/${workspace.slug}/home`, { replace: true })
    })()
  }, [done, queryClient, navigate, workspace.id, workspace.slug])

  // A failed activation may have found new questions (it re-checks everything): show them.
  const failed = job.activation_status === 'failed'
  useEffect(() => {
    if (failed) void queryClient.invalidateQueries({ queryKey: setupKeys.review(workspace.id) })
  }, [failed, queryClient, workspace.id])

  let message: string
  if (busy || done) message = 'Bringing in your records… This usually takes a few seconds.'
  else if (review.must_decide > 0)
    message = `${plural(review.must_decide, 'thing')} still need${review.must_decide === 1 ? 's' : ''} your decision before you can start.`
  else message = 'Everything is checked. Activating saves your records into your tables and opens your workspace.'

  return (
    <Card className="flex flex-wrap items-center gap-3 p-4">
      <p className="flex-1" aria-live="polite">
        {message}
      </p>
      <Button size="lg" disabled={!review.can_activate || busy || done} onClick={() => activate.mutate()}>
        {(busy || done) && <Loader2 className="animate-spin" aria-hidden="true" />}
        Activate workspace
      </Button>
      {(job.activation_status === 'failed' || activate.error) && !busy && (
        <p role="alert" className="flex w-full items-start gap-2 text-warning-text">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {activate.error ? errorMessage(activate.error) : job.activation_error}
        </p>
      )}
      {!busy && !done && (
        <p className="w-full text-sm text-text-secondary">
          Want a fresh design?{' '}
          <Link className="text-primary underline" to={`/w/${workspace.slug}/setup?again=1`}>
            Start again
          </Link>{' '}
          from your description and files. Your answers here are not kept.
        </p>
      )}
      {technical && <p className="w-full text-xs text-text-muted">AI cost for this build: ${Number(review.cost_usd).toFixed(4)}</p>}
    </Card>
  )
}
