import { AlertTriangle, ArrowLeft, ArrowRight, Check, CheckCircle2, Loader2, ScanEye, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import {
  flagText,
  ledgerPaths,
  useContinueBatch,
  useEditBatch,
  useLedgerBatch,
  type BatchEdit,
  type LedgerBatch,
  type LedgerBatchItem,
} from '@/api/ledgers'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, Input, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { cn } from '@/lib/utils'

type Page = LedgerBatch['pages'][number]
type Box = [number, number, number, number]

/**
 * The photo review (first of a photo import's two reviews): every photo added together, and
 * only what the AI flagged on them, each beside the spot on its photo. Clean pages never ask
 * for anything. Then the batch goes on to the data review: the setup review, or an import.
 */
export function PhotoReview() {
  const { batch = '' } = useParams()
  const { workspace } = useWorkspace()
  const query = useLedgerBatch(workspace.id, batch)

  if (query.isPending) return <p className="text-text-secondary">Loading your photos…</p>
  if (query.error) return <EmptyState title="We couldn't load these photos">They need a connection. Try again in a moment.</EmptyState>
  return <Review data={query.data} batch={batch} />
}

function Review({ data, batch }: { data: LedgerBatch; batch: string }) {
  const { workspace, tables } = useWorkspace()
  const edit = useEditBatch(workspace.id, batch)
  const send = useContinueBatch(workspace.id, batch)
  const toast = useToast()
  const navigate = useNavigate()
  const back = data.for_setup ? `/w/${workspace.slug}/setup` : `/w/${workspace.slug}/imports`
  const change = (body: BatchEdit) => edit.mutate(body, { onError: (e) => toast(errorMessage(e)) })
  const read = data.pages.filter((p) => p.status !== 'reading').length
  const table = tables.find((t) => t.id === data.table)
  const needsTable = !data.for_setup && !data.table
  const byPage = new Map<string, LedgerBatchItem[]>()
  for (const item of data.items) byPage.set(item.page, [...(byPage.get(item.page) ?? []), item])

  const onward = () =>
    send.mutate(undefined, {
      onSuccess: (result) => {
        if (result.for_setup) navigate(`/w/${workspace.slug}/setup`)
        else if (result.imports.length === 1) navigate(`/w/${workspace.slug}/imports/${result.imports[0]}`)
        else navigate(`/w/${workspace.slug}/imports`)
      },
      onError: (e) => toast(errorMessage(e)),
    })

  return (
    <div className="flex flex-col gap-5 pb-24">
      <Link to={back} className="flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
        <ArrowLeft className="size-4" aria-hidden="true" /> {data.for_setup ? 'Setup' : 'Imports'}
      </Link>

      <section className="overflow-hidden rounded-xl bg-brand text-on-brand shadow-sm" aria-labelledby="photo-review-title">
        <div className="flex flex-wrap items-end justify-between gap-4 px-6 pt-6">
          <div>
            <p className="text-xs font-semibold tracking-[0.2em] text-champagne-on-brand uppercase">Photo review · step 1 of 2</p>
            <h1 id="photo-review-title" className="mt-1 text-2xl font-semibold tracking-tight">
              Your ledger photos
            </h1>
            <p className="mt-1 text-sm text-on-brand/75">{summaryLine(data)}</p>
          </div>
          <Stepper />
        </div>
        <div className="mt-4 h-1 bg-white/10" aria-hidden="true">
          <div className="h-full bg-champagne-on-brand transition-all" style={{ width: `${data.pages.length ? (read / data.pages.length) * 100 : 0}%` }} />
        </div>
        <ul className="flex gap-3 overflow-x-auto px-6 py-5" aria-label="Pages">
          {data.pages.map((p, n) => (
            <Thumb key={p.id} page={p} index={n} />
          ))}
        </ul>
      </section>

      {data.reading > 0 && (
        <Card className="flex items-center gap-3 p-4" role="status">
          <Loader2 className="size-5 animate-spin text-ai" aria-hidden="true" />
          Reading {data.reading === 1 ? 'one page' : `${data.reading} pages`}, twice each to be sure. Anything that needs you shows up here.
        </Card>
      )}

      {!data.for_setup && data.columns.length > 0 && (
        <Card className="flex flex-col gap-3 p-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1.5 text-sm">
              <span className="font-medium">These rows go into</span>
              <Select value={data.table ?? ''} disabled={data.saved} onChange={(e) => change({ table: e.target.value })}>
                <option value="">Choose a table</option>
                {tables.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
              </Select>
            </label>
            <p className="pb-2 text-sm text-text-secondary">The AI picked these from your columns. Change any that are wrong.</p>
          </div>
          {table && (
            <div className="flex flex-wrap gap-3">
              {data.columns.map((c) => (
                <label key={c.heading} className="flex flex-col gap-1 text-xs">
                  <span className="font-medium text-text-secondary">“{c.heading}” fills</span>
                  <Select className="h-8 text-xs" value={c.field ?? ''} disabled={data.saved} onChange={(e) => change({ columns: { [c.heading]: e.target.value } })}>
                    <option value="">Leave out</option>
                    {table.fields.map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.label}
                      </option>
                    ))}
                  </Select>
                </label>
              ))}
            </div>
          )}
        </Card>
      )}

      {data.items.length > 0 && (
        <div className="flex flex-col gap-6">
          {data.pages
            .filter((p) => byPage.has(p.id))
            .map((p) => (
              <section key={p.id} id={`page-${p.id}`} className="flex flex-col gap-3" aria-label={p.name}>
                <h2 className="flex items-center gap-2 text-sm font-semibold text-text-secondary">
                  <ScanEye className="size-4 text-ai" aria-hidden="true" /> {p.name}
                  <span className="font-normal">· {byPage.get(p.id)!.length} to look at</span>
                </h2>
                {byPage.get(p.id)!.map((item) => (
                  <Loupe key={`${item.row}-${item.column ?? 'row'}`} item={item} page={p} onChange={change} />
                ))}
              </section>
            ))}
        </div>
      )}

      {data.reading === 0 && data.items.length === 0 && !data.saved && (
        <Card className="flex flex-col items-center gap-2 p-8 text-center">
          <CheckCircle2 className="size-10 text-success" aria-hidden="true" />
          <p className="text-lg font-semibold">Nothing on your photos needs you</p>
          <p className="max-w-md text-text-secondary">Every page read cleanly: both readings agree and any totals written add up. Next, check the data itself.</p>
        </Card>
      )}

      {data.saved && (
        <Card className="flex items-center gap-3 p-4">
          <Check className="size-5 text-success" aria-hidden="true" />
          {data.for_setup ? 'These pages were added to your setup files.' : 'These pages went on to an import.'}
          <Link to={data.for_setup ? back : data.imports.length === 1 ? `/w/${workspace.slug}/imports/${data.imports[0]}` : back} className="font-medium text-primary hover:underline">
            {data.for_setup ? 'Back to setup' : 'Open it'}
          </Link>
        </Card>
      )}

      {!data.saved && (
        <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center justify-end gap-3 border-t bg-canvas/95 px-1 py-3 backdrop-blur">
          {edit.isPending && <Loader2 className="size-4 animate-spin text-text-muted" aria-label="Saving" />}
          <p className="mr-auto text-sm text-text-secondary">
            {data.reading > 0
              ? 'Waiting for every page to be read.'
              : data.flagged > 0
                ? `${data.flagged} ${data.flagged === 1 ? 'thing' : 'things'} left on your photos.`
                : needsTable
                  ? 'Choose the table these rows go into.'
                  : 'Your photos are done.'}
          </p>
          <Button size="lg" disabled={!data.ready || needsTable || send.isPending} onClick={onward}>
            {send.isPending && <Loader2 className="animate-spin" />} Continue to the data <ArrowRight />
          </Button>
        </div>
      )}
    </div>
  )
}

function summaryLine(data: LedgerBatch): string {
  const pages = `${data.pages.length} ${data.pages.length === 1 ? 'page' : 'pages'}`
  if (data.saved) return `${pages} · done`
  if (data.reading > 0) return `${pages} · reading ${data.reading}`
  if (data.flagged === 0) return `${pages} · nothing to look at`
  return `${pages} · ${data.flagged} ${data.flagged === 1 ? 'thing' : 'things'} to look at`
}

function Stepper() {
  return (
    <ol className="flex items-center gap-2 text-xs" aria-label="Review steps">
      <li className="flex items-center gap-1.5 rounded-full bg-champagne-on-brand px-3 py-1 font-semibold text-brand" aria-current="step">
        1 Photos
      </li>
      <li aria-hidden="true" className="h-px w-5 bg-white/30" />
      <li className="flex items-center gap-1.5 rounded-full border border-white/30 px-3 py-1 text-on-brand/80">2 Data</li>
    </ol>
  )
}

function Thumb({ page, index }: { page: Page; index: number }) {
  const { workspace } = useWorkspace()
  const ready = page.status !== 'reading' && page.status !== 'failed'
  return (
    <li className="shrink-0">
      <a
        href={`#page-${page.id}`}
        className={cn(
          'group relative block h-32 w-24 overflow-hidden rounded-md bg-white/5 ring-2 ring-white/10 transition',
          page.flagged > 0 && 'ring-gold',
          page.status === 'failed' && 'ring-danger',
        )}
        title={page.name}
        aria-label={`${page.name}: ${thumbLabel(page)}`}
      >
        {ready && <img src={ledgerPaths.image(workspace.id, page.id)} alt="" className="h-full w-full object-cover opacity-90 group-hover:opacity-100" />}
        <span className="absolute top-1 left-1 rounded bg-black/55 px-1.5 text-[10px] text-white">{index + 1}</span>
        <span className="absolute right-1 bottom-1">
          {page.status === 'reading' && <Loader2 className="size-5 animate-spin text-champagne-on-brand" aria-hidden="true" />}
          {page.status === 'failed' && <AlertTriangle className="size-5 text-danger" aria-hidden="true" />}
          {ready && page.flagged > 0 && <span className="rounded-full bg-gold px-2 py-0.5 text-xs font-semibold text-brand">{page.flagged}</span>}
          {ready && page.flagged === 0 && (
            <span className="flex size-5 items-center justify-center rounded-full bg-success text-white">
              <Check className="size-3.5" aria-hidden="true" />
            </span>
          )}
        </span>
      </a>
    </li>
  )
}

function thumbLabel(page: Page): string {
  if (page.status === 'reading') return 'being read'
  if (page.status === 'failed') return `couldn't be read. ${page.error}`
  if (page.flagged > 0) return `${page.flagged} to look at`
  return 'read cleanly'
}

/** A magnified view of the spot on the photo, with the cell outlined. */
function Crop({ page, box, label }: { page: Page; box: Box | null; label: string }) {
  const { workspace } = useWorkspace()
  if (!box) return <div className="flex h-28 items-center justify-center rounded-md bg-brand/90 text-xs text-on-brand/70">No spot on the photo</div>
  const [t, l, b, r] = box.map((v) => v / 1000)
  const w = Math.min(1, Math.max((r - l) * 1.8, 0.45))
  const h = Math.min(1, Math.max((b - t) * 2.6, 0.08))
  const cl = Math.min(Math.max((l + r) / 2 - w / 2, 0), 1 - w)
  const ct = Math.min(Math.max((t + b) / 2 - h / 2, 0), 1 - h)
  const pct = (v: number) => `${v * 100}%`
  return (
    <div className="relative w-full overflow-hidden rounded-md bg-brand ring-1 ring-black/10" style={{ aspectRatio: `${w * page.width} / ${h * page.height}` }}>
      <img
        src={ledgerPaths.image(workspace.id, page.id)}
        alt={label}
        className="absolute max-w-none"
        style={{ width: pct(1 / w), height: pct(1 / h), left: pct(-cl / w), top: pct(-ct / h) }}
      />
      <div
        aria-hidden="true"
        className="absolute rounded-sm border-2 border-gold shadow-[0_0_0_9999px_rgba(11,26,51,0.22)]"
        style={{ left: pct((l - cl) / w), top: pct((t - ct) / h), width: pct((r - l) / w), height: pct((b - t) / h) }}
      />
    </div>
  )
}

function Loupe({ item, page, onChange }: { item: LedgerBatchItem; page: Page; onChange: (e: BatchEdit) => void }) {
  const [draft, setDraft] = useState(item.value ?? '')
  const where = { page: item.page, row: item.row }
  const reason = (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-xs font-semibold tracking-wide text-ai uppercase">AI flagged</span>
      {item.flags.map((f) => (
        <span key={f} className="rounded-full bg-ai-soft px-2 py-0.5 text-xs font-medium text-ai">
          {flagText(f)}
        </span>
      ))}
    </div>
  )

  if (item.column === null) {
    const cells = Object.entries(item.cells as Record<string, string>)
    return (
      <Card className="grid gap-4 p-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] md:items-center">
        <Crop page={page} box={item.box as Box | null} label={`Row ${item.row + 1} of ${page.name}`} />
        <div className="flex flex-col gap-3">
          {reason}
          <p className="text-sm">Is this a real row on the page?</p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
            {cells.map(([heading, text]) => (
              <div key={heading} className="contents">
                <dt className="text-text-secondary">{heading}</dt>
                <dd className="font-medium">{text || '—'}</dd>
              </div>
            ))}
          </dl>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={() => onChange({ keep_rows: [where] })}>
              <Check /> Keep the row
            </Button>
            <Button size="sm" variant="ghost" onClick={() => onChange({ remove_rows: [where] })}>
              <Trash2 /> Remove it
            </Button>
          </div>
        </div>
      </Card>
    )
  }

  const save = (value: string) => onChange({ cells: [{ ...where, column: item.column!, value }] })
  return (
    <Card className="grid gap-4 p-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] md:items-center">
      <Crop page={page} box={item.box as Box | null} label={`${item.heading}, row ${item.row + 1} of ${page.name}`} />
      <div className="flex flex-col gap-3">
        {reason}
        <div className="flex items-baseline gap-2">
          <span className="text-sm text-text-secondary">
            {item.heading}, row {item.row + 1}:
          </span>
          <span className="font-serif text-2xl italic">“{item.text || 'nothing readable'}”</span>
        </div>
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-text-secondary">It says</span>
          <Input
            value={draft}
            aria-label={`${item.heading}, row ${item.row + 1}: what it says`}
            inputMode={item.kind === 'number' ? 'decimal' : undefined}
            placeholder={item.kind === 'date' ? 'YYYY-MM-DD' : undefined}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') save(draft)
            }}
          />
        </label>
        {item.second != null && item.second !== item.value && (
          <button type="button" className="self-start text-left text-sm text-ai hover:underline" onClick={() => setDraft(item.second ?? '')}>
            The other reading says {item.second || 'nothing'}. Use that
          </button>
        )}
        <Button size="sm" className="self-start" onClick={() => save(draft)}>
          <Check /> {draft === (item.value ?? '') ? 'Looks right' : 'Save'}
        </Button>
      </div>
    </Card>
  )
}
