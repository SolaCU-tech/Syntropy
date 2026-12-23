import { AlertTriangle, Camera, Check, CheckCircle2, FileSpreadsheet, FolderOpen, Loader2, NotebookPen, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { isRunning, useAddImportFile, useImports, type ImportSummary } from '@/api/imports'
import { newBatchId, useAddLedger, useLedgers, type LedgerPageInfo } from '@/api/ledgers'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, PageHeader } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { formatDateTime } from '@/lib/format'
import { canManageMembers } from '@/lib/roles'

const STATUS: Record<ImportSummary['status'], { label: string; tone: 'neutral' | 'primary' | 'success' | 'warning' | 'danger' }> = {
  draft: { label: 'Not imported yet', tone: 'warning' },
  queued: { label: 'Waiting to start', tone: 'primary' },
  running: { label: 'Importing', tone: 'primary' },
  done: { label: 'Imported', tone: 'success' },
  failed: { label: 'Not imported', tone: 'danger' },
}

export function StatusBadge({ status }: { status: ImportSummary['status'] }) {
  const s = STATUS[status]
  return (
    <Badge tone={s.tone}>
      {isRunning({ status }) ? <Loader2 className="animate-spin" aria-hidden="true" /> : status === 'done' ? <Check aria-hidden="true" /> : null}
      {s.label}
    </Badge>
  )
}

/** The button that adds a CSV or Excel file and opens its import. */
export function AddFileButton({ label = 'Add a file' }: { label?: string }) {
  const { workspace } = useWorkspace()
  const add = useAddImportFile(workspace.id)
  const toast = useToast()
  const navigate = useNavigate()
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        className="sr-only"
        aria-label="Choose a CSV or Excel file"
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (!file) return
          add.mutate(file, {
            onSuccess: (imp) => navigate(`/w/${workspace.slug}/imports/${imp.id}`),
            onError: (err) => toast(errorMessage(err)),
          })
        }}
      />
      <Button disabled={add.isPending} onClick={() => input.current?.click()}>
        {add.isPending ? <Loader2 className="animate-spin" /> : <Upload />} {add.isPending ? 'Reading your file…' : label}
      </Button>
    </>
  )
}

/** The button that adds a photo of a handwritten ledger page and opens its check screen. */
const PHOTO_TYPES = ['image/jpeg', 'image/png', 'image/webp']
/** At most this many photos in one go: each page is read twice by the AI. */
export const MAX_LEDGER_PHOTOS = 30

/** Photos of ledger pages: several at once or a whole folder, one page per photo. Photos added
 * together are one batch, reviewed together on the photo review. */
export function AddLedgerButton({ label = 'Add ledger photos' }: { label?: string }) {
  const { workspace } = useWorkspace()
  const add = useAddLedger(workspace.id)
  const toast = useToast()
  const navigate = useNavigate()
  const files = useRef<HTMLInputElement>(null)
  const folder = useRef<HTMLInputElement>(null)
  const [sending, setSending] = useState<{ done: number; total: number } | null>(null)

  const send = async (list: FileList | null) => {
    const all = Array.from(list ?? [])
    const photos = all.filter((f) => PHOTO_TYPES.includes(f.type)).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))
    if (photos.length === 0) {
      if (all.length > 0) toast('No photos there. Use JPEG, PNG or WebP pictures.')
      return
    }
    if (photos.length > MAX_LEDGER_PHOTOS) {
      toast(`You can add up to ${MAX_LEDGER_PHOTOS} photos at a time. Choose fewer and add the rest next.`)
      return
    }
    const added: string[] = []
    const problems: string[] = []
    const batch = newBatchId()
    setSending({ done: 0, total: photos.length })
    for (const file of photos) {
      try {
        const page = await add.mutateAsync({ file, batch })
        added.push(page.id)
      } catch (err) {
        problems.push(`${file.name}: ${errorMessage(err)}`)
      }
      setSending((s) => s && { ...s, done: s.done + 1 })
    }
    setSending(null)
    problems.forEach((p) => toast(p))
    // On to the photo review, which shows the pages as they're read.
    if (added.length > 0) navigate(`/w/${workspace.slug}/imports/photos/${batch}`)
  }

  const input = (ref: typeof files, props: { folder?: boolean; label: string }) => (
    <input
      ref={ref}
      type="file"
      accept={PHOTO_TYPES.join(',')}
      multiple
      className="sr-only"
      aria-label={props.label}
      {...(props.folder ? { webkitdirectory: '' } : {})}
      onChange={(e) => {
        const list = e.target.files
        void send(list).finally(() => {
          e.target.value = ''
        })
      }}
    />
  )

  return (
    <>
      {input(files, { label: 'Choose photos of ledger pages' })}
      {input(folder, { folder: true, label: 'Choose a folder of ledger photos' })}
      <Button variant="outline" disabled={sending !== null} onClick={() => files.current?.click()}>
        {sending ? <Loader2 className="animate-spin" /> : <Camera />}{' '}
        {sending ? `Sending photo ${Math.min(sending.done + 1, sending.total)} of ${sending.total}…` : label}
      </Button>
      <Button variant="ghost" disabled={sending !== null} onClick={() => folder.current?.click()}>
        <FolderOpen /> Add a folder
      </Button>
    </>
  )
}

const LEDGER_STATUS: Record<LedgerPageInfo['status'], { label: string; tone: 'neutral' | 'primary' | 'success' | 'warning' | 'danger' }> = {
  reading: { label: 'Being read', tone: 'primary' },
  ready: { label: 'Ready to check', tone: 'warning' },
  failed: { label: "Couldn't be read", tone: 'danger' },
  saved: { label: 'Sent to import', tone: 'success' },
}

function LedgerList({ pages }: { pages: LedgerPageInfo[] }) {
  const { workspace } = useWorkspace()
  if (pages.length === 0) return null
  return (
    <Card className="p-0">
      <h2 className="border-b px-4 py-3 text-sm font-semibold">Ledger photos</h2>
      <ul className="flex flex-col divide-y">
        {pages.map((p) => {
          const s = LEDGER_STATUS[p.status]
          return (
            <li key={p.id} className="flex flex-wrap items-center gap-3 p-4">
              <NotebookPen className="size-5 shrink-0 text-text-secondary" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <Link
                  to={p.batch && p.status !== 'saved' ? `/w/${workspace.slug}/imports/photos/${p.batch}` : `/w/${workspace.slug}/imports/ledgers/${p.id}`}
                  className="font-medium text-ink hover:text-primary hover:underline">
                  {p.name || 'Ledger page'}
                </Link>
                {p.status === 'failed' && p.error && <p className="text-sm text-text-secondary">{p.error}</p>}
              </div>
              <div className="flex flex-col items-end gap-1">
                <Badge tone={s.tone}>
                  {p.status === 'reading' && <Loader2 className="animate-spin" aria-hidden="true" />}
                  {s.label}
                </Badge>
                <span className="text-xs text-text-secondary">{formatDateTime(p.saved_at ?? p.created_at)}</span>
              </div>
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

function counts(imp: ImportSummary): string {
  if (imp.report) {
    const parts = [`${imp.report.added.toLocaleString()} added to ${imp.table_label || 'your table'}`]
    if (imp.report.new_linked) parts.push(`${imp.report.new_linked.toLocaleString()} new linked records`)
    const left = imp.report.skipped + imp.report.duplicates
    if (left) parts.push(`${left.toLocaleString()} left out`)
    return parts.join(' · ')
  }
  if (imp.status === 'failed') return imp.error
  const rows = imp.counts.rows
  return `${rows.toLocaleString()} row${rows === 1 ? '' : 's'}${imp.table_label ? ` for ${imp.table_label}` : ''}`
}

/** Imports: upload history, add more files and import status (spec section 15). */
export function ImportsPage() {
  const { workspace } = useWorkspace()
  const allowed = canManageMembers(workspace.role)
  const list = useImports(allowed ? workspace.id : '')
  const ledgers = useLedgers(allowed ? workspace.id : '')
  const base = `/w/${workspace.slug}`

  if (!allowed) {
    return (
      <div>
        <PageHeader title="Imports" />
        <EmptyState icon={<FileSpreadsheet />} title="Only the owner or an admin can add files">
          Ask them if you have a spreadsheet that should come into Syntropy.
        </EmptyState>
      </div>
    )
  }

  return (
    <div>
      <PageHeader
        title="Imports"
        description="Add more spreadsheets and bring their rows into your tables. Nothing is saved until you press Import."
        actions={
          <div className="flex flex-wrap gap-2">
            <AddLedgerButton />
            <AddFileButton />
          </div>
        }
      />
      {list.isPending ? (
        <p className="text-text-secondary">Loading imports…</p>
      ) : list.error ? (
        <EmptyState title="We couldn't load your imports">Imports need a connection. Try again in a moment.</EmptyState>
      ) : (
        <div className="flex flex-col gap-3">
          {list.data.imports.length === 0 && (
            <EmptyState icon={<Upload />} title="No files added since setup">
              Add a CSV or Excel file, for example this month's sales, and we'll match its columns to your tables.
            </EmptyState>
          )}
          {ledgers.data && <LedgerList pages={ledgers.data} />}
          {list.data.imports.length > 0 && (
            <Card className="p-0">
              <ul className="flex flex-col divide-y">
                {list.data.imports.map((imp) => (
                  <li key={imp.id} className="flex flex-wrap items-center gap-3 p-4">
                    {imp.status === 'failed' ? (
                      <AlertTriangle className="size-5 shrink-0 text-danger" aria-hidden="true" />
                    ) : (
                      <FileSpreadsheet className="size-5 shrink-0 text-text-secondary" aria-hidden="true" />
                    )}
                    <div className="min-w-0 flex-1">
                      <Link to={`${base}/imports/${imp.id}`} className="font-medium text-ink hover:text-primary hover:underline">
                        {imp.file_name}
                      </Link>
                      {imp.sheet && imp.sheet !== imp.file_name.replace(/\.[^.]+$/, '') && <span className="text-text-secondary">, sheet {imp.sheet}</span>}
                      <p className="text-sm text-text-secondary">{counts(imp)}</p>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <StatusBadge status={imp.status} />
                      <span className="text-xs text-text-secondary">
                        {imp.created_by ? `${imp.created_by}, ` : ''}
                        {formatDateTime(imp.finished_at ?? imp.created_at)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            </Card>
          )}
          {list.data.setup && (
            <Card className="flex flex-wrap items-center gap-3 p-4">
              <CheckCircle2 className="size-5 shrink-0 text-success" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <p className="font-medium">When you set up the workspace</p>
                <p className="text-sm text-text-secondary">
                  {list.data.setup.records.toLocaleString()} records from {list.data.setup.files.join(', ') || 'your description'}
                </p>
              </div>
              <span className="text-xs text-text-secondary">
                {list.data.setup.by ? `${list.data.setup.by}, ` : ''}
                {formatDateTime(list.data.setup.at)}
              </span>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
