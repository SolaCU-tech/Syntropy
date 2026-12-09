import { ArrowLeft, Pin, Play, Save } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { isNetworkError } from '@/api/client'
import { useCreateReport, useRunQuery } from '@/api/ask'
import { useReport, useUpdateReport, type QueryResult, type Report } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, Input, Label, PageHeader, Select } from '@/components/ui/field'
import { chartFor } from '@/features/analysis/result'
import { Kpis, ResultView } from '@/features/analysis/ResultView'
import { QueryBuilder } from '@/features/ask/QueryBuilder'
import type { Ast } from '@/features/ask/query'
import { useSSD, useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'

type Chart = NonNullable<Report['chart']>

const CHARTS: [Chart, string][] = [
  ['auto', 'Choose for me'],
  ['bar', 'Bars'],
  ['line', 'Line over time'],
  ['number', 'Just the numbers'],
  ['table', 'Table'],
]

function errorText(error: unknown): string {
  if (isNetworkError(error)) return 'Reports need a connection. Try again when you are back online.'
  return error instanceof Error ? error.message : 'Something went wrong. Try again.'
}

/** Build a custom report: what to count or add up, grouped and filtered, then save it (spec s.10). */
export function NewReportPage() {
  return <Builder />
}

/** Change a saved report's question, title or chart. */
export function EditReportPage() {
  const { reportId = '' } = useParams()
  const { workspace } = useWorkspace()
  const report = useReport(workspace.id, reportId)
  if (report.isPending) return <p className="text-text-secondary">Loading the report…</p>
  if (report.error || !report.data) return <EmptyState title="We couldn't open this report">It may have been deleted.</EmptyState>
  return <Builder key={report.data.id} report={report.data} />
}

function Builder({ report }: { report?: Report }) {
  const { workspace, tables } = useWorkspace()
  const ssd = useSSD()
  const navigate = useNavigate()
  const base = `/w/${workspace.slug}`
  const [title, setTitle] = useState(report?.title ?? '')
  const [description, setDescription] = useState(report?.description ?? '')
  const [chart, setChart] = useState<Chart>(report?.chart ?? 'auto')
  const [query, setQuery] = useState<Ast>((report?.query as Ast | undefined) ?? { table: tables[0]?.id ?? ssd.tables[0].id, measures: [{ agg: 'count' }] })
  const [result, setResult] = useState<{ query: Ast; data: QueryResult } | null>(null)
  const run = useRunQuery(workspace.id)
  const create = useCreateReport(workspace.id)
  const update = useUpdateReport(workspace.id)
  const saving = create.isPending || update.isPending
  const saveError = create.error ?? update.error

  if (!canSaveReports(workspace.role)) {
    return <EmptyState title="Viewers can't make reports">Ask the owner or an admin if you need a new report.</EmptyState>
  }

  const preview = () => run.mutate(query, { onSuccess: (data) => setResult({ query, data }) })
  const save = (pinned: boolean) => {
    const body = { title: title.trim().slice(0, 120) || 'My report', description: description.trim().slice(0, 300), query, chart }
    if (report) {
      update.mutate({ id: report.id, change: body }, { onSuccess: () => navigate(`${base}/reports/${report.id}`) })
    } else {
      create.mutate({ ...body, pinned }, { onSuccess: (saved) => navigate(`${base}/reports/${saved.id}`) })
    }
  }
  const stale = result && JSON.stringify(result.query) !== JSON.stringify(query)

  return (
    <div className="flex flex-col gap-5">
      <Link to={report ? `${base}/reports/${report.id}` : `${base}/reports`} className="inline-flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
        <ArrowLeft className="size-4" aria-hidden="true" /> {report ? report.title : 'Reports'}
      </Link>
      <PageHeader
        title={report ? 'Change report' : 'New report'}
        description="Pick what to count or add up, how to split it and which records to include. Preview it, then save."
      />

      <Card className="grid gap-4 p-4 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="report-title">Title</Label>
          <Input id="report-title" value={title} maxLength={120} placeholder="For example: Sales by product this month" onChange={(e) => setTitle(e.target.value)} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="report-chart">Show it as</Label>
          <Select id="report-chart" value={chart} onChange={(e) => setChart(e.target.value as Chart)}>
            {CHARTS.map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </Select>
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <Label htmlFor="report-description">Description (optional)</Label>
          <Input id="report-description" value={description} maxLength={300} onChange={(e) => setDescription(e.target.value)} />
        </div>
      </Card>

      <section aria-label="What the report shows" className="flex flex-col gap-3">
        <QueryBuilder ssd={ssd} tables={tables} value={query} onChange={setQuery} />
        <Button variant="outline" className="self-start" disabled={run.isPending} onClick={preview}>
          <Play /> {run.isPending ? 'Running…' : result ? 'Update the preview' : 'Preview'}
        </Button>
        {run.error && <p className="text-sm text-danger">{errorText(run.error)}</p>}
      </section>

      {result && (
        <section aria-label="Preview" className={`flex flex-col gap-3 ${stale ? 'opacity-60' : ''}`}>
          {stale && <p className="text-sm text-text-secondary">You changed the report. Update the preview to see the new numbers.</p>}
          {chartFor(result.data, chart) === 'number' ? <Kpis totals={result.data} /> : <ResultView result={result.data} chart={chart} ast={result.query} />}
        </section>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={saving} onClick={() => save(false)}>
          <Save /> {report ? 'Save changes' : 'Save report'}
        </Button>
        {!report && (
          <Button variant="outline" disabled={saving} onClick={() => save(true)}>
            <Pin /> Save and pin to Home
          </Button>
        )}
        {saveError && <p className="text-sm text-danger">{errorText(saveError)}</p>}
      </div>
    </div>
  )
}
