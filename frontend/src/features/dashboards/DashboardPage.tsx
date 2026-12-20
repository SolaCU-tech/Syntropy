import 'react-grid-layout/css/styles.css'
import 'react-resizable/css/styles.css'

import { ArrowLeft, LayoutGrid, Loader2, Plus, Save, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import ReactGridLayout, { useContainerWidth, type Layout } from 'react-grid-layout'
import { Link, useNavigate, useParams } from 'react-router'

import { useDashboard, useDeleteDashboard, useUpdateDashboard, type Dashboard, type Tile } from '@/api/dashboards'
import { PERIOD_LABELS, useReports, useRunReport, type Report } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, Label, PageHeader, Select } from '@/components/ui/field'
import { chartFor } from '@/features/analysis/result'
import { Kpis, ResultChart } from '@/features/analysis/ResultView'
import { useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'

const COLUMNS = 12
const ROW_HEIGHT = 60
const NARROW = 640 // below this, tiles stack one under another

/** One report on the dashboard, run for the dashboard's date range when it has a date. */
function TileView({ report, period, onRemove }: { report: Report; period: string; onRemove?: () => void }) {
  const { workspace } = useWorkspace()
  const run = useRunReport(workspace.id, report.id, { period: report.date_field ? period : 'all', compare: false })
  const result = run.data?.result
  const kind = result ? chartFor(result, report.chart) : null
  return (
    <Card className="flex h-full min-h-40 flex-col gap-3 overflow-hidden p-4">
      <div className="flex items-start gap-2">
        <Link to={`/w/${workspace.slug}/reports/${report.id}`} className="font-medium text-ink hover:text-primary hover:underline">
          {report.title}
        </Link>
        {onRemove && (
          <Button variant="ghost" size="icon" className="tile-cancel ml-auto size-7" aria-label={`Take ${report.title} off`} onClick={onRemove}>
            <X />
          </Button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {run.isPending ? (
          <p className="text-sm text-text-secondary">Running…</p>
        ) : run.error || !result ? (
          <p className="text-sm text-text-secondary">This report couldn't run just now.</p>
        ) : !result.rows.length ? (
          <p className="text-sm text-text-secondary">No records in this period.</p>
        ) : kind === 'line' || kind === 'bar' ? (
          <ResultChart result={{ ...result, rows: result.rows.slice(0, 12) }} kind={kind} fill />
        ) : (
          <Kpis totals={run.data?.totals ?? result} />
        )}
      </div>
    </Card>
  )
}

function toLayout(tiles: Tile[]): Layout {
  return tiles.map((t, i) => ({ i: `${i}:${t.report}`, x: t.x, y: t.y, w: t.w, h: t.h, minW: 2, minH: 2 }))
}

function fromLayout(layout: Layout): Tile[] {
  return [...layout]
    .sort((a, b) => a.y - b.y || a.x - b.x)
    .map((item) => ({ report: item.i.split(':')[1], x: item.x, y: item.y, w: item.w, h: item.h }))
}

/** Where a new tile goes: under everything else, half the width. */
function nextTile(tiles: Tile[], report: string): Tile {
  const bottom = tiles.reduce((most, t) => Math.max(most, t.y + t.h), 0)
  return { report, x: 0, y: bottom, w: 6, h: 5 }
}

function Grid({ dashboard, reports }: { dashboard: Dashboard; reports: Report[] }) {
  const { workspace } = useWorkspace()
  const update = useUpdateDashboard(workspace.id)
  const editable = canSaveReports(workspace.role)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Tile[]>(dashboard.tiles ?? [])
  const [adding, setAdding] = useState('')
  const [period, setPeriod] = useState(dashboard.period ?? 'this_month')
  const { width, containerRef } = useContainerWidth({ initialWidth: 0 })
  const byId = new Map(reports.map((r) => [r.id, r]))
  const tiles = (editing ? draft : (dashboard.tiles ?? [])).filter((t) => byId.has(t.report))
  const narrow = width < NARROW

  const choosePeriod = (next: string) => {
    setPeriod(next as Dashboard['period'] & string)
    if (editable) update.mutate({ id: dashboard.id, change: { period: next as Dashboard['period'] } })
  }
  const startEditing = () => {
    setDraft(dashboard.tiles ?? [])
    setEditing(true)
  }
  const save = () => update.mutate({ id: dashboard.id, change: { tiles: draft } }, { onSuccess: () => setEditing(false) })
  const add = () => {
    if (!adding) return
    setDraft((now) => [...now, nextTile(now, adding)])
    setAdding('')
  }
  const remove = (index: number) => setDraft((now) => now.filter((_, i) => i !== index))

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <Label htmlFor="dashboard-period">Date range</Label>
          <Select id="dashboard-period" value={period} onChange={(e) => choosePeriod(e.target.value)}>
            {Object.entries(PERIOD_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </Select>
        </div>
        <p className="pb-2 text-sm text-text-secondary">Every report here with a date uses this range.</p>
        {editable && !editing && (
          <Button variant="outline" className="ml-auto" onClick={startEditing}>
            <LayoutGrid /> Arrange
          </Button>
        )}
        {editing && (
          <div className="ml-auto flex flex-wrap items-end gap-2">
            <Select aria-label="Report to add" value={adding} onChange={(e) => setAdding(e.target.value)} className="w-56">
              <option value="">Add a report…</option>
              {reports.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.title}
                </option>
              ))}
            </Select>
            <Button variant="outline" onClick={add} disabled={!adding}>
              <Plus /> Add
            </Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button onClick={save} disabled={update.isPending}>
              {update.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save layout
            </Button>
          </div>
        )}
      </div>
      {update.error && (
        <p role="alert" className="text-sm text-danger">
          {update.error instanceof Error ? update.error.message : "The dashboard couldn't be saved."}
        </p>
      )}
      {editing && !narrow && <p className="text-sm text-text-secondary">Drag a report to move it; drag its corner to resize it.</p>}

      <div ref={containerRef}>
        {!tiles.length ? (
          <EmptyState icon={<LayoutGrid />} title="No reports on this dashboard yet">
            {editable ? 'Press Arrange, then add the reports you want to see together.' : 'Someone who can save reports can add some.'}
          </EmptyState>
        ) : narrow ? (
          <div className="flex flex-col gap-3">
            {tiles
              .map((t, i) => ({ t, i }))
              .sort((a, b) => a.t.y - b.t.y || a.t.x - b.t.x)
              .map(({ t, i }) => (
                <TileView key={`${i}:${t.report}`} report={byId.get(t.report)!} period={period} onRemove={editing ? () => remove(i) : undefined} />
              ))}
          </div>
        ) : (
          <ReactGridLayout
            layout={toLayout(tiles)}
            width={width}
            gridConfig={{ cols: COLUMNS, rowHeight: ROW_HEIGHT }}
            dragConfig={{ enabled: editing, cancel: '.tile-cancel, a' }}
            resizeConfig={{ enabled: editing }}
            onLayoutChange={(layout) => editing && setDraft(fromLayout(layout))}
          >
            {tiles.map((t, i) => (
              <div key={`${i}:${t.report}`} className={editing ? 'cursor-move' : undefined}>
                <TileView report={byId.get(t.report)!} period={period} onRemove={editing ? () => remove(i) : undefined} />
              </div>
            ))}
          </ReactGridLayout>
        )}
      </div>
    </div>
  )
}

/** A custom dashboard (FR-24): saved reports on a grid with one date range. */
export function DashboardPage() {
  const { dashboardId = '' } = useParams()
  const { workspace } = useWorkspace()
  const dashboard = useDashboard(workspace.id, dashboardId)
  const reports = useReports(workspace.id)
  const remove = useDeleteDashboard(workspace.id)
  const navigate = useNavigate()
  const base = `/w/${workspace.slug}`

  if (dashboard.error) {
    return (
      <EmptyState title="We couldn't open this dashboard">
        It may have been deleted. <Link to={`${base}/reports`}>Back to reports</Link>
      </EmptyState>
    )
  }
  return (
    <div className="flex flex-col gap-4">
      <div>
        <Link to={`${base}/reports`} className="mb-2 inline-flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
          <ArrowLeft className="size-4" /> Reports
        </Link>
        <PageHeader
          title={dashboard.data?.title ?? 'Dashboard'}
          description={dashboard.data?.description}
          actions={
            dashboard.data &&
            canSaveReports(workspace.role) && (
              <Button
                variant="ghost"
                size="sm"
                disabled={remove.isPending}
                onClick={() => remove.mutate(dashboard.data.id, { onSuccess: () => navigate(`${base}/reports`) })}
              >
                <Trash2 /> Delete dashboard
              </Button>
            )
          }
        />
      </div>
      {dashboard.isPending || reports.isPending ? (
        <p className="text-text-secondary">Loading the dashboard…</p>
      ) : (
        dashboard.data && <Grid key={dashboard.data.id} dashboard={dashboard.data} reports={reports.data ?? []} />
      )}
    </div>
  )
}
