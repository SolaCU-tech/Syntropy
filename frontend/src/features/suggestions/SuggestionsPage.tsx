import { Loader2, ScanSearch, Sparkles } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'

import { useProposals, useScan, type Proposal } from '@/api/changes'
import { Button } from '@/components/ui/button'
import { EmptyState, PageHeader, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { canManageMembers } from '@/lib/roles'
import { cn } from '@/lib/utils'

import { QualityPanel } from './QualityPanel'
import { SuggestionCard } from './SuggestionCard'

type Tab = 'waiting' | 'done' | 'quality'
const TABS: { value: Tab; label: string }[] = [
  { value: 'waiting', label: 'Waiting for you' },
  { value: 'done', label: 'Done' },
  { value: 'quality', label: 'Data quality' },
]

function Feed({ items, empty, kind }: { items: Proposal[] | undefined; empty: string; kind: string }) {
  const shown = (items ?? []).filter((p) => !kind || p.kind === kind)
  if (items && !shown.length) return <EmptyState icon={<Sparkles />} title={empty} />
  return (
    <div className="flex flex-col gap-4">
      {shown.map((p) => (
        <SuggestionCard key={`${p.id}-${p.status}`} proposal={p} />
      ))}
    </div>
  )
}

/** Suggestions (spec section 19): fixes and improvements for the owner to approve. */
export function SuggestionsPage() {
  const { workspace } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const tab = (params.get('tab') as Tab | null) ?? 'waiting'
  const [kind, setKind] = useState('')
  // The suggestion the data-quality panel asked to see, scrolled to once the feed shows it.
  const focus = useRef<string | null>(null)
  const allowed = canManageMembers(workspace.role)
  const waiting = useProposals(workspace.id, 'open', allowed && tab === 'waiting')
  const done = useProposals(workspace.id, 'done', allowed && tab === 'done')
  const scan = useScan(workspace.id)
  const toast = useToast()

  useEffect(() => {
    if (!focus.current || tab !== 'waiting' || !waiting.data) return
    document.getElementById(`suggestion-${focus.current}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    focus.current = null
  }, [tab, waiting.data])

  if (!allowed) {
    return <EmptyState title="Suggestions are for owners and admins">Ask the owner of this business about changes you'd like.</EmptyState>
  }
  const choose = (next: Tab) => setParams(next === 'waiting' ? {} : { tab: next }, { replace: true })
  const check = () =>
    scan.mutate(undefined, {
      onSuccess: ({ created }) =>
        toast(created ? `Found ${created} new ${created === 1 ? 'suggestion' : 'suggestions'}.` : 'Nothing new to suggest.'),
      onError: (error) => toast((error as Error).message),
    })

  return (
    <>
      <PageHeader
        title="Suggestions"
        description="Fixes and improvements Syntropy found in your data. Nothing changes until the owner approves it."
        actions={
          <Button variant="outline" onClick={check} disabled={scan.isPending}>
            {scan.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />} Check my data now
          </Button>
        }
      />
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Suggestions" className="inline-flex rounded-md border bg-surface p-0.5">
          {TABS.map((t) => (
            <button
              key={t.value}
              type="button"
              role="tab"
              aria-selected={tab === t.value}
              onClick={() => choose(t.value)}
              className={cn(
                'rounded px-3 py-1.5 text-sm text-text-secondary',
                tab === t.value && 'bg-secondary font-medium text-primary',
              )}
            >
              {t.label}
              {t.value === 'waiting' && waiting.data && waiting.data.length > 0 && ` (${waiting.data.length})`}
            </button>
          ))}
        </div>
        {tab !== 'quality' && (
          <Select aria-label="Kind of suggestion" value={kind} onChange={(e) => setKind(e.target.value)} className="w-48">
            <option value="">All kinds</option>
            <option value="structure">Structure</option>
            <option value="data_fix">Data fixes</option>
            <option value="report">Report ideas</option>
          </Select>
        )}
      </div>
      {tab === 'waiting' &&
        (waiting.error ? (
          <EmptyState title="We couldn't load suggestions">{(waiting.error as Error).message}</EmptyState>
        ) : (
          <Feed items={waiting.data} kind={kind} empty="Nothing waiting. Check your data now, or come back tomorrow." />
        ))}
      {tab === 'done' && <Feed items={done.data} kind={kind} empty="Nothing approved or declined yet." />}
      {tab === 'quality' && (
        <QualityPanel
          onShowSuggestion={(id) => {
            focus.current = id
            choose('waiting')
          }}
        />
      )}
    </>
  )
}
