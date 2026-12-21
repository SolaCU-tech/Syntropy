import { ArrowRight, Check, Clock, Code, Loader2, RotateCcw, Sparkles, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { staleProposal, useProposalAction, type Impact, type Proposal, type ProposalAction } from '@/api/changes'
import { isNetworkError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Badge, Card } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { formatDateTime } from '@/lib/format'

const KIND: Record<Proposal['kind'], string> = {
  structure: 'Structure',
  data_fix: 'Data fix',
  report: 'Report idea',
}

const RISK: Record<Proposal['risk'], { label: string; tone: 'neutral' | 'warning' | 'danger' }> = {
  low: { label: 'Low risk', tone: 'neutral' },
  medium: { label: 'Medium risk', tone: 'warning' },
  high: { label: 'High risk', tone: 'danger' },
}

const DONE: Partial<Record<Proposal['status'], { label: string; tone: 'success' | 'neutral' | 'danger' }>> = {
  applied: { label: 'Applied', tone: 'success' },
  declined: { label: 'Declined', tone: 'neutral' },
  failed: { label: 'Failed', tone: 'danger' },
  undone: { label: 'Undone', tone: 'neutral' },
}

/** The before/after view the owner sees before approving (spec section 19). */
export function BeforeAfter({ impact }: { impact: Impact }) {
  const [technical, setTechnical] = useState(false)
  const { workspace } = useWorkspace()
  const base = `/w/${workspace.slug}`
  return (
    <div className="flex flex-col gap-4 rounded-md border bg-canvas p-3 text-sm">
      {impact.tables.length > 0 && impact.tables.some((t) => t.before.join() !== t.after.join()) && (
        <div className="flex flex-col gap-3">
          {impact.tables
            .filter((t) => t.before.join() !== t.after.join())
            .map((t) => {
              const added = t.after.filter((f) => !t.before.includes(f))
              return (
                <div key={t.id}>
                  <p className="font-medium text-ink">
                    {t.label} {t.new && <Badge tone="primary">New table</Badge>}
                  </p>
                  <ul className="mt-1 flex flex-wrap gap-1.5" aria-label={`Fields of ${t.label} after the change`}>
                    {t.after.map((f) => (
                      <li key={f}>
                        <Badge tone={added.includes(f) ? 'success' : 'neutral'}>
                          {added.includes(f) && <span className="sr-only">New: </span>}
                          {f}
                        </Badge>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            })}
        </div>
      )}
      {impact.examples.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <caption className="pb-1 text-left text-text-secondary">
              {impact.records.changed > impact.examples.length
                ? `The first ${impact.examples.length} of ${impact.records.changed.toLocaleString('en-NG')} records that change`
                : 'Records that change'}
            </caption>
            <thead>
              <tr className="border-b text-text-secondary">
                <th className="py-1 pr-3 font-medium">Record</th>
                <th className="py-1 pr-3 font-medium">Field</th>
                <th className="py-1 pr-3 font-medium">Before</th>
                <th className="py-1 font-medium">After</th>
              </tr>
            </thead>
            <tbody>
              {impact.examples.map((e, i) => (
                <tr key={i} className="border-b last:border-0">
                  <td className="py-1 pr-3">{e.record}</td>
                  <td className="py-1 pr-3">{e.field}</td>
                  <td className="py-1 pr-3 text-text-secondary">{e.before}</td>
                  <td className="py-1 font-medium text-ink">
                    <span className="inline-flex items-center gap-1">
                      <ArrowRight className="size-3 text-text-muted" aria-hidden="true" /> {e.after}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {impact.forms.length > 0 && (
        <ul className="list-disc pl-5 text-text-secondary">
          {impact.forms.map((f) => (
            <li key={f}>{f}</li>
          ))}
        </ul>
      )}
      {impact.reports.length > 0 && (
        <p className="text-text-secondary">
          These reports keep working:{' '}
          {impact.reports.map((r, i) => (
            <span key={r.id}>
              {i > 0 && ', '}
              <Link to={`${base}/reports/${r.id}`} className="text-primary hover:underline">
                {r.title}
              </Link>
            </span>
          ))}
          .
        </p>
      )}
      <div>
        <Button variant="ghost" size="sm" aria-expanded={technical} onClick={() => setTechnical(!technical)}>
          <Code /> {technical ? 'Hide the change operations' : 'Show the change operations'}
        </Button>
        {technical && <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-surface p-3 text-xs">{JSON.stringify(impact.operations, null, 2)}</pre>}
      </div>
    </div>
  )
}

/** One suggestion: what, why, the evidence, what it changes, and Approve, Later or Decline. */
export function SuggestionCard({ proposal: initial }: { proposal: Proposal }) {
  const { workspace } = useWorkspace()
  const act = useProposalAction(workspace.id)
  const [proposal, setProposal] = useState(initial)
  const [reviewing, setReviewing] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const owner = workspace.role === 'owner'
  const open = proposal.status === 'pending' || proposal.status === 'later'
  const done = DONE[proposal.status]
  const busy = act.isPending

  const run = (action: ProposalAction) => {
    setMessage(null)
    act.mutate(
      { id: proposal.id, action },
      {
        onSuccess: (next) => {
          setProposal(next)
          setReviewing(false)
        },
        onError: (error) => {
          const updated = staleProposal(error)
          if (updated) {
            setProposal(updated)
            setReviewing(true)
          }
          setMessage(isNetworkError(error) ? 'This needs a connection.' : (error as Error).message)
        },
      },
    )
  }

  return (
    <Card id={`suggestion-${proposal.id}`} className="flex flex-col gap-3 border-l-4 border-l-ai p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h2 className="flex items-start gap-2 font-medium text-ink">
          <Sparkles className="mt-0.5 size-4 shrink-0 text-ai" aria-hidden="true" />
          {proposal.title}
        </h2>
        <div className="flex flex-wrap gap-1.5">
          <Badge>{KIND[proposal.kind]}</Badge>
          {open && <Badge tone={RISK[proposal.risk].tone}>{RISK[proposal.risk].label}</Badge>}
          {proposal.status === 'later' && (
            <Badge>
              <Clock /> Set aside
            </Badge>
          )}
          {done && <Badge tone={done.tone}>{done.label}</Badge>}
        </div>
      </div>
      {proposal.explanation && <p className="text-text-secondary">{proposal.explanation}</p>}
      {proposal.evidence.length > 0 && (
        <div className="rounded-md bg-ai-soft px-3 py-2 text-sm">
          <p className="font-medium text-ink">What we found</p>
          <ul className="list-disc pl-5 text-text-secondary">
            {proposal.evidence.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </div>
      )}
      <ul className="flex flex-col gap-0.5 text-sm text-ink">
        {proposal.impact.lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>

      {reviewing && <BeforeAfter impact={proposal.impact} />}
      {message && (
        <p role="alert" className="text-sm text-danger">
          {message}
        </p>
      )}
      {proposal.status === 'failed' && proposal.error && <p className="text-sm text-danger">{proposal.error}</p>}
      {proposal.status === 'applied' && proposal.undo_blockers.length > 0 && (
        <p className="text-sm text-text-secondary">Can't be undone now: {proposal.undo_blockers.join(' ')}</p>
      )}
      {proposal.report_id && (
        <Link to={`/w/${workspace.slug}/reports/${proposal.report_id}`} className="text-sm font-medium text-ai hover:underline">
          Open the report
        </Link>
      )}
      {proposal.applied_at && (
        <p className="text-xs text-text-muted">
          {proposal.status === 'undone' && proposal.undone_at
            ? `Undone ${formatDateTime(proposal.undone_at)}`
            : `Applied ${formatDateTime(proposal.applied_at)}`}
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {open && owner && !reviewing && (
          <Button size="sm" onClick={() => setReviewing(true)}>
            <Check /> Approve…
          </Button>
        )}
        {open && owner && reviewing && (
          <>
            <Button size="sm" onClick={() => run('approve')} disabled={busy}>
              {busy ? <Loader2 className="animate-spin" /> : <Check />} Apply this change
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setReviewing(false)} disabled={busy}>
              Cancel
            </Button>
          </>
        )}
        {open && !reviewing && (
          <>
            {!owner && (
              <Button size="sm" variant="outline" onClick={() => setReviewing(true)}>
                See what changes
              </Button>
            )}
            {proposal.status === 'pending' && (
              <Button size="sm" variant="outline" onClick={() => run('later')} disabled={busy}>
                <Clock /> Later
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={() => run('decline')} disabled={busy}>
              <X /> Decline
            </Button>
          </>
        )}
        {!open && !reviewing && proposal.status !== 'declined' && (
          <Button size="sm" variant="ghost" onClick={() => setReviewing(true)}>
            See what changed
          </Button>
        )}
        {!open && reviewing && (
          <Button size="sm" variant="ghost" onClick={() => setReviewing(false)}>
            Hide
          </Button>
        )}
        {proposal.status === 'applied' && owner && proposal.can_undo && (
          <Button size="sm" variant="outline" onClick={() => run('undo')} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <RotateCcw />} Undo
          </Button>
        )}
      </div>
    </Card>
  )
}
