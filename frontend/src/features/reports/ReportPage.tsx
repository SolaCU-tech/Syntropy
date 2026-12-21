import { ArrowLeft, Pencil } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { exportPaths } from '@/api/exports'
import { FREQUENCY_LABELS, PERIOD_LABELS, useReport, useReportSchedule, useRunReport, useSetReportSchedule, type Frequency } from '@/api/reports'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { EmptyState, Label, PageHeader, Select } from '@/components/ui/field'
import type { QueryAst, Ref } from '@/features/analysis/result'
import { ExportButton } from '@/features/exports/ExportButton'
import { CrossTable } from '@/features/analysis/CrossTable'
import { Kpis, ResultView } from '@/features/analysis/ResultView'
import { useWorkspace } from '@/features/workspace/context'
import { formatDate } from '@/lib/format'
import { canExport, canSaveReports } from '@/lib/roles'

import { PinButton } from './ReportsIndex'

function periodText(start: string | null, end: string | null) {
  if (!start && !end) return 'All time'
  if (start && end && start === end) return formatDate(start)
  return `${start ? formatDate(start) : 'Start'} to ${end ? formatDate(end) : 'today'}`
}

/** One report: a date range, the KPI row, its chart and the rows behind it. */
export function ReportPage() {
  const { reportId = '' } = useParams()
  const { workspace } = useWorkspace()
  const report = useReport(workspace.id, reportId)
  const [period, setPeriod] = useState<string | null>(null)
  const [compare, setCompare] = useState(true)
  const dated = !!report.data?.date_field
  const chosen = period ?? (dated ? (report.data?.default_period ?? 'all') : 'all')
  const run = useRunReport(workspace.id, reportId, { period: chosen, compare: dated && compare, enabled: !!report.data })
  const base = `/w/${workspace.slug}`
  const exportParams = new URLSearchParams(dated ? { period: chosen } : {})

  if (report.error) {
    return (
      <EmptyState title="We couldn't open this report">
        It may have been deleted. <Link to={`${base}/reports`}>Back to reports</Link>
      </EmptyState>
    )
  }
  const data = run.data
  return (
    <div className="flex flex-col gap-6">
      <div>
        <Link to={`${base}/reports`} className="mb-2 inline-flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
          <ArrowLeft className="size-4" /> Reports
        </Link>
        <PageHeader
          title={report.data?.title ?? 'Report'}
          description={report.data?.description}
          actions={
            report.data && (
              <>
                {canSaveReports(workspace.role) && (
                  <Button variant="ghost" size="sm" asChild>
                    <Link to={`${base}/reports/${report.data.id}/edit`}>
                      <Pencil /> Change
                    </Link>
                  </Button>
                )}
                <PinButton report={report.data} />
                {canExport(workspace.role) && (
                  <>
                    <ExportButton
                      path={exportPaths.report(workspace.id, report.data.id, 'csv')}
                      params={exportParams}
                      fallbackName="report.csv"
                      label="Export this report to CSV"
                    >
                      CSV
                    </ExportButton>
                    <ExportButton
                      path={exportPaths.report(workspace.id, report.data.id, 'pdf')}
                      params={exportParams}
                      fallbackName="report.pdf"
                      label="Export this report to PDF"
                    >
                      PDF
                    </ExportButton>
                  </>
                )}
              </>
            )
          }
        />
      </div>

      {dated && (
        <div className="flex flex-wrap items-end gap-4">
          <div className="flex flex-col gap-1">
            <Label htmlFor="report-period">Date range</Label>
            <Select id="report-period" value={chosen} onChange={(e) => setPeriod(e.target.value)}>
              {Object.entries(PERIOD_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
          {chosen !== 'all' && (
            <label className="flex h-11 items-center gap-2 text-sm">
              <input type="checkbox" checked={compare} onChange={(e) => setCompare(e.target.checked)} className="size-4" />
              Compare with the previous period
            </label>
          )}
          {data && <p className="pb-3 text-sm text-text-secondary">{periodText(data.period.start, data.period.end)}</p>}
        </div>
      )}

      {run.isPending || report.isPending ? (
        <p className="text-text-secondary">Running the report…</p>
      ) : run.error ? (
        <EmptyState title="This report couldn't run">
          {run.error instanceof Error ? run.error.message : 'Try again in a moment.'}
        </EmptyState>
      ) : (
        data && (
          <>
            {data.totals && <Kpis totals={data.totals} previous={data.previous_totals} />}
            {data.previous_period?.start && (
              <p className="-mt-3 text-sm text-text-secondary">
                Previous period: {periodText(data.previous_period.start, data.previous_period.end)}
              </p>
            )}
            {report.data?.chart === 'pivot' && data.result.columns.filter((c) => c.role === 'dimension').length === 2 ? (
              <CrossTable result={data.result} margins={data.margins} totals={data.totals} />
            ) : (
              <ResultView
                result={data.result}
                chart={report.data?.chart}
                ast={report.data?.query as QueryAst}
                dateField={report.data?.date_field as Ref | null}
                period={data.period}
              />
            )}
            {canExport(workspace.role) && report.data && <EmailMe reportId={report.data.id} />}
          </>
        )
      )}
    </div>
  )
}



/** "Email me this report" (Phase 7): owners and admins, like exports, since it carries rows. */
function EmailMe({ reportId }: { reportId: string }) {
  const { workspace } = useWorkspace()
  const schedule = useReportSchedule(workspace.id, reportId, true)
  const set = useSetReportSchedule(workspace.id, reportId)
  if (!schedule.data) return null
  return (
    <div className="flex flex-wrap items-end gap-3 border-t pt-4">
      <div className="flex flex-col gap-1">
        <Label htmlFor="report-email">Email me this report</Label>
        <Select
          id="report-email"
          value={schedule.data.frequency ?? ''}
          disabled={set.isPending}
          onChange={(e) => set.mutate((e.target.value || null) as Frequency | null)}
        >
          <option value="">Never</option>
          {Object.entries(FREQUENCY_LABELS).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <p className="pb-3 text-sm text-text-secondary">
        {set.error ? errorMessage(set.error) : schedule.data.frequency ? 'Sent to your email with every row as a CSV file.' : 'It comes with every row as a CSV file.'}
      </p>
    </div>
  )
}
