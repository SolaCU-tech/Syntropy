import { AlertTriangle, ArrowLeft, Check, Loader2, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import {
  flagText,
  ledgerPaths,
  needsCheck,
  useEditLedger,
  useImportLedger,
  useLedger,
  type LedgerCell,
  type LedgerColumn,
  type LedgerPageDetail,
  type LedgerReading,
} from '@/api/ledgers'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, Input, PageHeader, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { cn } from '@/lib/utils'

type Spot = { row: number; column: string } | null

/** Check a ledger page (Phase 7, step 4): the photo beside what was read from it. */
export function LedgerPage() {
  const { pageId = '' } = useParams()
  const { workspace } = useWorkspace()
  const page = useLedger(workspace.id, pageId)
  const imports = `/w/${workspace.slug}/imports`
  const setup = page.data?.for_setup === true
  const back = setup ? `/w/${workspace.slug}/setup` : imports

  if (page.isPending) return <p className="text-text-secondary">Loading the page…</p>
  if (page.error) return <EmptyState title="We couldn't load this page">It needs a connection. Try again in a moment.</EmptyState>
  const p = page.data
  return (
    <div className="flex flex-col gap-4">
      <Link to={back} className="flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
        <ArrowLeft className="size-4" aria-hidden="true" /> {setup ? 'Setup' : 'Imports'}
      </Link>
      <PageHeader
        title={p.name}
        description={
          setup
            ? 'Check what was read from your ledger page. Then we use it like a spreadsheet to set up your tables.'
            : 'Check what was read from your ledger page. Nothing is saved until you import it.'
        }
      />
      {p.status === 'reading' && (
        <Card className="flex items-center gap-3 p-4" role="status">
          <Loader2 className="size-5 animate-spin text-ai" aria-hidden="true" /> Reading your page twice, to be sure. This takes about a minute.
        </Card>
      )}
      {p.status === 'failed' && (
        <Card className="flex items-center gap-3 p-4" role="alert">
          <AlertTriangle className="size-5 text-danger" aria-hidden="true" /> We couldn't read this page. {p.error}
        </Card>
      )}
      {p.status === 'saved' && p.data_import && (
        <Card className="flex items-center gap-3 p-4">
          <Check className="size-5 text-success" aria-hidden="true" /> These rows went to an import.
          <Link to={`${imports}/${p.data_import}`} className="font-medium text-primary hover:underline">
            Open the import
          </Link>
        </Card>
      )}
      {p.status === 'saved' && p.source_file && (
        <Card className="flex items-center gap-3 p-4">
          <Check className="size-5 text-success" aria-hidden="true" /> This page was added to your setup files.
          <Link to={back} className="font-medium text-primary hover:underline">
            Back to setup
          </Link>
        </Card>
      )}
      {p.reading && (p.status === 'ready' || p.status === 'saved') && <Checker page={p} reading={p.reading} />}
    </div>
  )
}

function Checker({ page, reading }: { page: LedgerPageDetail; reading: LedgerReading }) {
  const { workspace, tables } = useWorkspace()
  const edit = useEditLedger(workspace.id, page.id)
  const send = useImportLedger(workspace.id, page.id)
  const toast = useToast()
  const navigate = useNavigate()
  const [spot, setSpot] = useState<Spot>(null)
  const locked = page.status !== 'ready'
  const table = tables.find((t) => t.id === reading.table)
  const open = reading.flagged
  const setup = page.for_setup

  const change = (body: Parameters<typeof edit.mutate>[0]) => edit.mutate(body, { onError: (e) => toast(errorMessage(e)) })
  const box = spot ? reading.rows[spot.row]?.cells[spot.column]?.box : null

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <Card className="relative self-start overflow-hidden p-0">
        <img src={ledgerPaths.image(workspace.id, page.id)} alt={`Photo of ${page.name}`} className="block w-full" />
        {box && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute rounded-sm border-2 border-gold bg-gold/15"
            style={{ top: `${box[0] / 10}%`, left: `${box[1] / 10}%`, height: `${(box[2] - box[0]) / 10}%`, width: `${(box[3] - box[1]) / 10}%` }}
          />
        )}
      </Card>
      <div className="flex min-w-0 flex-col gap-4">
        <Card className="flex flex-wrap items-end gap-3 p-4">
          {!setup && (
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="font-medium">These rows go into</span>
            <Select value={reading.table ?? ''} disabled={locked} onChange={(e) => change({ table: e.target.value })}>
              <option value="">Choose a table</option>
              {tables.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </Select>
          </label>
          )}
          <p className="text-sm text-text-secondary">
            {open === 0 ? 'Every cell is checked.' : `${open} ${open === 1 ? 'cell needs' : 'cells need'} a look: confirm or correct the highlighted ones.`}
          </p>
        </Card>
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-surface-muted text-left">
                {reading.columns.map((c) => (
                  <th key={c.key} className="min-w-28 p-2 align-bottom font-medium">
                    <div>{c.heading}</div>
                    {!setup && (
                    <Select
                      aria-label={`Field for ${c.heading}`}
                      className="mt-1 h-8 text-xs"
                      disabled={locked || !table}
                      value={c.field ?? ''}
                      onChange={(e) => change({ columns: { [c.key]: e.target.value } })}
                    >
                      <option value="">Leave out</option>
                      {table?.fields.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.label}
                        </option>
                      ))}
                    </Select>
                    )}
                  </th>
                ))}
                <th className="w-10" />
              </tr>
            </thead>
            <tbody>
              {reading.rows.map((row, i) => (
                <tr key={i} className={cn('border-b last:border-0', row.flags.length > 0 && !row.checked && 'bg-warning/10')}>
                  {reading.columns.map((c) => (
                    <td key={c.key} className="p-1 align-top">
                      <CellEditor
                        column={c}
                        cell={row.cells[c.key]}
                        locked={locked}
                        onFocus={() => setSpot({ row: i, column: c.key })}
                        onSave={(value) => change({ cells: [{ row: i, column: c.key, value }] })}
                      />
                    </td>
                  ))}
                  <td className="p-1 align-top">
                    {!locked && (
                      <Button variant="ghost" size="icon" aria-label={`Remove row ${i + 1}`} onClick={() => change({ remove_rows: [i] })}>
                        <Trash2 />
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {reading.rows.some((r) => r.flags.length > 0 && !r.checked) && (
            <p className="border-t p-2 text-xs text-text-secondary">
              Highlighted rows were seen by only one of the two readings. Check them against the photo, then confirm a cell or remove the row.
            </p>
          )}
          {!locked && (
            <div className="border-t p-2">
              <Button variant="ghost" size="sm" onClick={() => change({ add_row: true })}>
                <Plus /> Add a row
              </Button>
            </div>
          )}
        </Card>
        {reading.totals.length > 0 && (
          <Card className="p-4">
            <h2 className="mb-2 font-semibold">Totals written on the page</h2>
            <ul className="flex flex-col gap-1 text-sm">
              {reading.totals.map((t, n) => {
                const col = reading.columns.find((c) => c.key === t.column)
                return (
                  <li key={n} className="flex flex-wrap items-center gap-2">
                    <span>
                      {t.label || 'Total'} of {col?.heading ?? 'a column'}: written {t.text}, the rows add up to {t.sum}
                    </span>
                    {t.status === 'matches' ? (
                      <Badge tone="success">
                        <Check aria-hidden="true" /> Adds up
                      </Badge>
                    ) : (
                      <Badge tone="warning">{t.status === 'differs' ? 'Doesn’t add up' : 'Can’t check yet'}</Badge>
                    )}
                  </li>
                )
              })}
            </ul>
          </Card>
        )}
        {reading.notes && <p className="text-sm text-text-secondary">Note from the reading: {reading.notes}</p>}
        {!locked && (
          <div className="flex items-center justify-end gap-3">
            {edit.isPending && <Loader2 className="size-4 animate-spin text-text-muted" aria-label="Saving" />}
            <Button
              disabled={open > 0 || (!setup && !reading.table) || send.isPending}
              onClick={() =>
                send.mutate(undefined, {
                  onSuccess: (p) => {
                    if (p.source_file) navigate(`/w/${workspace.slug}/setup`)
                    else if (p.data_import) navigate(`/w/${workspace.slug}/imports/${p.data_import}`)
                  },
                  onError: (e) => toast(errorMessage(e)),
                })
              }
            >
              {send.isPending && <Loader2 className="animate-spin" />} {setup ? 'Use for setup' : 'Continue to import'}
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}

function CellEditor({
  column,
  cell,
  locked,
  onFocus,
  onSave,
}: {
  column: LedgerColumn
  cell: LedgerCell
  locked: boolean
  onFocus: () => void
  onSave: (value: string) => void
}) {
  const [draft, setDraft] = useState(cell.value ?? '')
  const [seen, setSeen] = useState(cell.value)
  if (seen !== cell.value) {
    setSeen(cell.value)
    setDraft(cell.value ?? '')
  }
  const flagged = needsCheck(cell)
  const label = `${column.heading}: written “${cell.text || 'nothing'}”`
  return (
    <div className={cn('flex flex-col gap-1 rounded p-1', flagged && 'bg-warning/15 ring-1 ring-warning')}>
      <Input
        aria-label={label}
        aria-invalid={flagged || undefined}
        value={draft}
        disabled={locked}
        inputMode={column.kind === 'number' ? 'decimal' : undefined}
        placeholder={column.kind === 'date' ? 'YYYY-MM-DD' : undefined}
        className="h-8"
        onFocus={onFocus}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft !== (cell.value ?? '')) onSave(draft)
        }}
      />
      {flagged && (
        <div className="flex flex-col gap-1 text-xs">
          <span className="text-warning-text">
            {cell.flags.map(flagText).join('. ')}
            {cell.second != null && cell.second !== cell.value ? `. The other reading: ${cell.second || 'nothing'}` : ''}
          </span>
          {cell.text && <span className="text-text-secondary">Written: {cell.text}</span>}
          {!locked && (
            <Button type="button" size="sm" variant="outline" className="h-7 self-start" onClick={() => onSave(draft)}>
              <Check /> Looks right
            </Button>
          )}
        </div>
      )}
      {!flagged && cell.notes.length > 0 && <span className="text-xs text-text-muted">{cell.notes.join(' ')}</span>}
    </div>
  )
}
