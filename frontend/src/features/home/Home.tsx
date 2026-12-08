import { CircleAlert, CloudOff, Plus, RefreshCw } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { Link } from 'react-router'

import { isNetworkError } from '@/api/client'
import { useQueue, useTables } from '@/api/hooks'
import { useInsights, useKpis, useRefreshInsights } from '@/api/insights'
import { Button } from '@/components/ui/button'
import { TableIcon } from '@/components/table-icon'
import { Card } from '@/components/ui/field'
import { useAuth } from '@/features/auth/auth-context'
import { InsightCard } from '@/features/insights/InsightCard'
import { KpiRow } from '@/features/insights/KpiRow'
import { SetupCard } from '@/features/setup/SetupCard'
import { useWorkspace } from '@/features/workspace/context'
import { formatDate, todayISO } from '@/lib/format'
import { singularLabel } from '@/lib/ssd'

// Pinned report charts bring the chart library, so they load after the rest of Home.
const PinnedReports = lazy(() => import('@/features/reports/PinnedReports').then((m) => ({ default: m.PinnedReports })))

/** Insight cards (spec section 19): computed by the server, newest finding first. */
function Insights({ ws }: { ws: string }) {
  const insights = useInsights(ws)
  const refresh = useRefreshInsights(ws)
  const cards = insights.data ?? []
  return (
    <section aria-labelledby="insights-heading">
      <div className="mb-3 flex items-center gap-2">
        <h2 id="insights-heading" className="font-semibold">
          Insights
        </h2>
        <Button variant="ghost" size="sm" className="ml-auto" disabled={refresh.isPending} onClick={() => refresh.mutate()}>
          <RefreshCw className={refresh.isPending ? 'animate-spin' : undefined} /> {refresh.isPending ? 'Checking…' : 'Check now'}
        </Button>
      </div>
      {insights.isPending ? (
        <p className="text-text-secondary">Looking at your records…</p>
      ) : insights.error ? (
        <p className="text-text-secondary">
          {isNetworkError(insights.error) ? 'Insights need a connection. They will be here when you are back online.' : "We couldn't load insights just now."}
        </p>
      ) : cards.length === 0 ? (
        <p className="text-text-secondary">Nothing stands out right now. We check your records every night.</p>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {cards.map((card) => (
            <InsightCard key={card.id} insight={card} />
          ))}
        </div>
      )}
    </section>
  )
}

/** Home: greeting, KPIs, insights, quick actions and what needs attention, or the next setup step. */
export function Home() {
  const { workspace, ssd } = useWorkspace()
  const { user } = useAuth()
  const queue = useQueue(workspace.id)
  const tables = useTables(workspace.id)
  const attention = queue.filter((op) => op.status !== 'pending').length
  // Records imported with something we couldn't read (spec section 17).
  const flagged = (ssd?.tables ?? [])
    .map((t) => ({ table: t, count: tables.data?.find((s) => s.table_id === t.id)?.needs_check_count ?? 0 }))
    .filter((f) => f.count > 0)
  const waiting = queue.length - attention
  const base = `/w/${workspace.slug}`
  const kpis = useKpis(workspace.id, !!ssd)

  return (
    <div className="flex flex-col gap-8">
      <div>
        <p className="text-text-secondary">{formatDate(todayISO())}</p>
        <h1 className="text-2xl font-semibold tracking-tight">
          Hello{user?.first_name ? `, ${user.first_name}` : ''}. Here's {workspace.name}.
        </h1>
      </div>

      {!ssd ? (
        <SetupCard />
      ) : (
        <>
          {!!kpis.data?.length && (
            <section aria-label="Key numbers">
              <KpiRow kpis={kpis.data} base={base} />
            </section>
          )}

          <section aria-labelledby="quick-heading">
            <h2 id="quick-heading" className="mb-3 font-semibold">
              Quick actions
            </h2>
            <div className="flex flex-wrap gap-2">
              {ssd.tables.map((t) => (
                <Link
                  key={t.id}
                  to={`${base}/forms/${t.key}`}
                  className="inline-flex h-11 items-center gap-2 rounded-md border bg-surface px-4 font-medium shadow-sm hover:bg-secondary"
                >
                  <Plus className="size-4 text-primary" /> New {singularLabel(t).toLowerCase()}
                </Link>
              ))}
            </div>
          </section>

          {(queue.length > 0 || flagged.length > 0) && (
            <section aria-labelledby="attention-heading" className="flex flex-col gap-2">
              <h2 id="attention-heading" className="mb-1 font-semibold">
                Needs your attention
              </h2>
              {queue.length > 0 && (
                <Link to={`${base}/sync`}>
                  <Card className="flex items-center gap-3 p-4 hover:shadow-md">
                    {attention ? <CircleAlert className="size-5 text-warning-text" /> : <CloudOff className="size-5 text-text-secondary" />}
                    <span>
                      {attention > 0 && `${attention} change${attention === 1 ? '' : 's'} need${attention === 1 ? 's' : ''} a decision. `}
                      {waiting > 0 && `${waiting} change${waiting === 1 ? ' is' : 's are'} waiting to sync.`}
                    </span>
                  </Card>
                </Link>
              )}
              {flagged.map(({ table, count }) => (
                <Link key={table.id} to={`${base}/tables/${table.key}?needs_check=true`}>
                  <Card className="flex items-center gap-3 p-4 hover:shadow-md">
                    <CircleAlert className="size-5 text-warning-text" />
                    <span>
                      {count.toLocaleString('en-NG')} {count === 1 ? singularLabel(table).toLowerCase() : table.label.toLowerCase()}{' '}
                      need{count === 1 ? 's' : ''} a check
                    </span>
                  </Card>
                </Link>
              ))}
            </section>
          )}

          <Insights ws={workspace.id} />

          <Suspense fallback={null}>
            <PinnedReports />
          </Suspense>

          <section aria-labelledby="tables-heading">
            <h2 id="tables-heading" className="mb-3 font-semibold">
              Your tables
            </h2>
            <div className="grid gap-3 sm:grid-cols-3">
              {ssd.tables.map((t) => {
                const count = tables.data?.find((s) => s.table_id === t.id)?.record_count
                return (
                  <Link key={t.id} to={`${base}/tables/${t.key}`}>
                    <Card className="flex items-center gap-3 p-4 hover:shadow-md">
                      <TableIcon name={t.icon} className="size-5 text-primary" />
                      <span className="font-medium">{t.label}</span>
                      <span className="ml-auto text-text-secondary tabular">{count?.toLocaleString('en-NG') ?? ''}</span>
                    </Card>
                  </Link>
                )
              })}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
