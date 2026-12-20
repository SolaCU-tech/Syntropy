import { Link } from 'react-router'

import { useReports, useRunReport, type Report } from '@/api/reports'
import { Card } from '@/components/ui/field'
import { chartFor } from '@/features/analysis/result'
import { Kpis, ResultChart } from '@/features/analysis/ResultView'
import { useWorkspace } from '@/features/workspace/context'

function Pinned({ report }: { report: Report }) {
  const { workspace } = useWorkspace()
  const run = useRunReport(workspace.id, report.id, { period: report.default_period ?? 'all', compare: false })
  const result = run.data?.result
  const kind = result ? chartFor(result, report.chart) : null
  return (
    <Card className="flex flex-col gap-3 p-4">
      <Link to={`/w/${workspace.slug}/reports/${report.id}`} className="font-medium text-ink hover:text-primary hover:underline">
        {report.title}
      </Link>
      {run.isPending ? (
        <p className="text-sm text-text-secondary">Running…</p>
      ) : run.error || !result ? (
        <p className="text-sm text-text-secondary">This report couldn't run just now.</p>
      ) : !result.rows.length ? (
        <p className="text-sm text-text-secondary">No records in this period yet.</p>
      ) : kind === 'line' || kind === 'bar' ? (
        <ResultChart result={{ ...result, rows: result.rows.slice(0, 8) }} kind={kind} />
      ) : (
        <Kpis totals={run.data?.totals ?? result} />
      )}
    </Card>
  )
}

/** Reports pinned to Home, each with its chart for the default date range. */
export function PinnedReports() {
  const { workspace } = useWorkspace()
  const reports = useReports(workspace.id)
  const pinned = (reports.data ?? []).filter((r) => r.pinned)
  if (!pinned.length) return null
  return (
    <section aria-labelledby="pinned-heading">
      <h2 id="pinned-heading" className="mb-3 font-semibold">
        Pinned reports
      </h2>
      <div className="grid gap-3 lg:grid-cols-2">
        {pinned.map((r) => (
          <Pinned key={r.id} report={r} />
        ))}
      </div>
    </section>
  )
}
