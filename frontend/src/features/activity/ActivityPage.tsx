import { Activity as ActivityIcon, ChevronLeft, ChevronRight } from 'lucide-react'
import { Link, useSearchParams } from 'react-router'

import { isNetworkError } from '@/api/client'
import { useActivity, type AuditEvent } from '@/api/team'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, PageHeader, Select } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { formatDateTime } from '@/lib/format'
import { canManageMembers } from '@/lib/roles'
import { tableById } from '@/lib/ssd'

const GROUPS: { value: string; label: string; managers?: boolean }[] = [
  { value: '', label: 'Everything' },
  { value: 'records', label: 'Record changes' },
  { value: 'imports', label: 'Imports' },
  { value: 'structure', label: 'Structure' },
  { value: 'sync', label: 'Sync conflicts' },
  { value: 'reports', label: 'Reports' },
  { value: 'exports', label: 'Exports', managers: true },
  { value: 'members', label: 'Members', managers: true },
  { value: 'settings', label: 'Settings', managers: true },
]

/** One line of the timeline: who did what, when, with a link to the record if it still exists. */
export function EventLine({ event, linkRecords = true }: { event: AuditEvent; linkRecords?: boolean }) {
  const { workspace, ssd } = useWorkspace()
  const table = ssd && event.table_id ? tableById(ssd, event.table_id) : undefined
  const changed = (event.data as { changed?: Record<string, unknown> } | null)?.changed
  const fields =
    table && changed && event.kind === 'record_updated'
      ? Object.keys(changed)
          .map((id) => table.fields.find((f) => f.id === id)?.label)
          .filter(Boolean)
      : []
  const linkable = linkRecords && table && event.record_id && event.kind !== 'record_deleted'
  return (
    <li className="flex gap-3 py-3">
      <span className="mt-2 size-2 shrink-0 rounded-full bg-primary/60" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-ink">
          {linkable ? (
            <Link to={`/w/${workspace.slug}/tables/${table.key}/${event.record_id}`} className="hover:text-primary hover:underline">
              {event.summary}
            </Link>
          ) : (
            event.summary
          )}
        </p>
        {fields.length > 0 && <p className="text-sm text-text-secondary">Changed {fields.join(', ')}</p>}
        <p className="text-xs text-text-muted">
          {event.actor?.name ?? 'Syntropy'} · {formatDateTime(event.created_at, workspace.timezone)}
        </p>
      </div>
    </li>
  )
}

/** Activity (spec section 18): imports, edits, structure changes, sync conflicts and members. */
export function ActivityPage() {
  const { workspace } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const activity = useActivity(workspace.id, params)
  const page = Number(params.get('page') ?? '1')
  const groups = GROUPS.filter((g) => !g.managers || canManageMembers(workspace.role))

  function set(key: string, value: string | null) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key !== 'page') next.delete('page')
    setParams(next)
  }

  return (
    <div>
      <PageHeader
        title="Activity"
        description="What has happened in this workspace, newest first."
        actions={
          <Select aria-label="Show" value={params.get('group') ?? ''} onChange={(e) => set('group', e.target.value || null)} className="w-48">
            {groups.map((g) => (
              <option key={g.value} value={g.value}>
                {g.label}
              </option>
            ))}
          </Select>
        }
      />
      {activity.isPending ? (
        <p className="text-text-secondary">Loading activity…</p>
      ) : activity.error ? (
        <EmptyState title="We couldn't load the activity">
          {isNetworkError(activity.error) ? 'Activity needs a connection.' : 'Try again in a moment.'}
        </EmptyState>
      ) : activity.data.results.length === 0 ? (
        <EmptyState icon={<ActivityIcon />} title="Nothing here yet">
          Changes to your records, imports and members show up here.
        </EmptyState>
      ) : (
        <Card className="px-4">
          <ul className="divide-y">
            {activity.data.results.map((event) => (
              <EventLine key={event.id} event={event} />
            ))}
          </ul>
          {(activity.data.next || activity.data.previous) && (
            <div className="flex items-center justify-between border-t py-3">
              <Button variant="ghost" size="sm" disabled={!activity.data.previous} onClick={() => set('page', String(page - 1))}>
                <ChevronLeft /> Newer
              </Button>
              <span className="text-sm text-text-secondary">Page {page}</span>
              <Button variant="ghost" size="sm" disabled={!activity.data.next} onClick={() => set('page', String(page + 1))}>
                Older <ChevronRight />
              </Button>
            </div>
          )}
        </Card>
      )}
    </div>
  )
}

/** A record's own history, on its page. */
export function RecordHistory({ recordId }: { recordId: string }) {
  const { workspace } = useWorkspace()
  const activity = useActivity(workspace.id, new URLSearchParams({ record: recordId, page_size: '20' }))
  if (activity.isPending || activity.error || activity.data.results.length === 0) return null
  return (
    <section aria-labelledby="history-heading">
      <h2 id="history-heading" className="mb-2 font-semibold">
        History
      </h2>
      <Card className="px-4">
        <ul className="divide-y">
          {activity.data.results.map((event) => (
            <EventLine key={event.id} event={event} linkRecords={false} />
          ))}
        </ul>
      </Card>
    </section>
  )
}
