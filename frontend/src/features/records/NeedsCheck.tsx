import { useQueryClient } from '@tanstack/react-query'
import { CircleAlert, FileSpreadsheet } from 'lucide-react'
import { useState } from 'react'

import { api, isNetworkError, paths, type RecordDetail } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Badge, Card } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'

/** Records imported with something we couldn't read carry this until someone checks them. */
export function NeedsCheckBadge() {
  return (
    <Badge tone="warning">
      <CircleAlert /> Needs check
    </Badge>
  )
}

/** Why a record needs a check, with "Mark as checked" (spec section 17, after activation). */
export function NeedsCheckCard({
  workspaceId,
  tableId,
  record,
  canEdit,
}: {
  workspaceId: string
  tableId: string
  record: RecordDetail
  canEdit: boolean
}) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const reasons = record.flags.flatMap((f) => f.reasons)

  async function markChecked() {
    setBusy(true)
    setProblem(null)
    try {
      await api(paths.recordCheck(workspaceId, tableId, record.id), { method: 'POST' })
      await queryClient.invalidateQueries({ predicate: (q) => q.queryKey[1] === workspaceId })
      toast('Marked as checked.')
    } catch (error) {
      setProblem(isNetworkError(error) ? 'This needs a connection.' : 'We couldn’t save that. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="flex flex-col gap-3 border-warning/40 bg-warning/5 p-4">
      <p className="flex items-center gap-2 font-medium text-warning-text">
        <CircleAlert className="size-4" aria-hidden="true" /> This record needs a check
      </p>
      {reasons.length > 0 && (
        <ul className="list-disc pl-6 text-sm">
          {reasons.map((reason, i) => (
            <li key={i}>{reason}</li>
          ))}
        </ul>
      )}
      <p className="text-sm text-text-secondary">Fix anything that's wrong with Edit, then mark it as checked.</p>
      {canEdit && (
        <div>
          <Button size="sm" variant="outline" onClick={markChecked} disabled={busy}>
            Mark as checked
          </Button>
        </div>
      )}
      {problem && (
        <p role="alert" className="text-sm text-danger">
          {problem}
        </p>
      )}
    </Card>
  )
}

/** "Imported from sales.xlsx, row 214". */
export function Origin({ origin }: { origin: NonNullable<RecordDetail['origin']> }) {
  const rows = origin.source_rows
  const where =
    rows.length === 0
      ? ''
      : rows.length === 1
        ? `, row ${rows[0]}`
        : rows.length <= 5
          ? `, rows ${rows.join(', ')}`
          : `, ${rows.length.toLocaleString('en-NG')} rows from row ${rows[0]}`
  return (
    <p className="flex items-center gap-2 text-xs text-text-muted">
      <FileSpreadsheet className="size-3.5" aria-hidden="true" />
      Imported from {origin.source_file}
      {origin.source_sheet && /\.xlsx$/i.test(origin.source_file) ? ` (${origin.source_sheet})` : ''}
      {where}
    </p>
  )
}
