import { BarChart3, Pin, PinOff, Plus } from 'lucide-react'
import { Link } from 'react-router'

import { useReports, useUpdateReport, type Report } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, PageHeader } from '@/components/ui/field'
import { Dashboards } from '@/features/dashboards/Dashboards'
import { useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'

export function PinButton({ report }: { report: Report }) {
  const { workspace } = useWorkspace()
  const update = useUpdateReport(workspace.id)
  const pinned = !!report.pinned
  if (!canSaveReports(workspace.role)) return null
  return (
    <Button
      variant="ghost"
      size="sm"
      disabled={update.isPending}
      aria-pressed={pinned}
      onClick={() => update.mutate({ id: report.id, change: { pinned: !pinned } })}
    >
      {pinned ? <PinOff /> : <Pin />} {pinned ? 'Unpin from Home' : 'Pin to Home'}
    </Button>
  )
}

/** Saved and starter reports (spec section 10). */
export function ReportsIndex() {
  const { workspace } = useWorkspace()
  const reports = useReports(workspace.id)
  const base = `/w/${workspace.slug}`
  return (
    <div>
      <PageHeader
        title="Reports"
        description="Answers you come back to. They always use your latest records."
        actions={
          canSaveReports(workspace.role) && (
            <Button asChild>
              <Link to={`${base}/reports/new`}>
                <Plus /> New report
              </Link>
            </Button>
          )
        }
      />
      <Dashboards />
      {reports.isPending ? (
        <p className="text-text-secondary">Loading reports…</p>
      ) : reports.error ? (
        <EmptyState title="We couldn't load your reports">Reports need a connection. Try again in a moment.</EmptyState>
      ) : !reports.data?.length ? (
        <EmptyState icon={<BarChart3 />} title="No reports yet">
          Starter reports appear once your workspace is set up.
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {reports.data.map((report) => (
            <li key={report.id}>
              <Card className="flex h-full flex-col gap-2 p-4">
                <div className="flex items-start gap-2">
                  <Link to={`${base}/reports/${report.id}`} className="font-medium text-ink hover:text-primary hover:underline">
                    {report.title}
                  </Link>
                  {report.starter_key && <Badge className="ml-auto">Starter</Badge>}
                </div>
                {report.description && <p className="text-sm text-text-secondary">{report.description}</p>}
                <div className="mt-auto -ml-2">
                  <PinButton report={report} />
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
