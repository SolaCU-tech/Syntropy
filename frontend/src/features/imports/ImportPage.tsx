import { AlertTriangle, ArrowLeft, Check, CheckCircle2, Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import {
  isRunning,
  useDecideImport,
  useDiscardImport,
  useImport,
  useRunImport,
  useUpdateImport,
  type ImportDetail,
  type ImportItem,
} from '@/api/imports'
import { errorMessage, type Decision } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, Label, PageHeader, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { ItemRow } from '@/features/setup/Checks'
import { choiceLabel } from '@/features/setup/labels'
import { useWorkspace } from '@/features/workspace/context'
import { canManageMembers } from '@/lib/roles'

import { StatusBadge } from './ImportsPage'

const SHOWN = 10

const STATE: Record<ImportDetail['preview']['rows'][number]['state'], { label: string; tone: 'success' | 'warning' | 'neutral' }> = {
  ready: { label: 'Ready', tone: 'success' },
  check: { label: 'To decide', tone: 'warning' },
  skip: { label: 'Left out', tone: 'neutral' },
  duplicate: { label: 'Already there', tone: 'neutral' },
}

/** One import: choose the sheet, table and columns, decide what's unclear, then import. */
export function ImportPage() {
  const { importId = '' } = useParams()
  const { workspace } = useWorkspace()
  const query = useImport(canManageMembers(workspace.role) ? workspace.id : '', importId)
  const base = `/w/${workspace.slug}`

  const back = (
    <Link to={`${base}/imports`} className="mb-2 inline-flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
      <ArrowLeft className="size-4" aria-hidden="true" /> Imports
    </Link>
  )
  if (!canManageMembers(workspace.role)) {
    return <EmptyState title="Only the owner or an admin can add files" />
  }
  if (query.isPending) return <p className="text-text-secondary">Loading the import…</p>
  if (query.error || !query.data) {
    return (
      <div>
        {back}
        <EmptyState title="We couldn't open this import">
          It may have been removed, or you're offline. <Link to={`${base}/imports`}>Back to imports</Link>
        </EmptyState>
      </div>
    )
  }
  const imp = query.data
  return (
    <div>
      {back}
      <PageHeader
        title={imp.file_name}
        description={imp.sheet && imp.sheets.length > 1 ? `Sheet ${imp.sheet}` : undefined}
        actions={<StatusBadge status={imp.status} />}
      />
      {isRunning(imp) ? (
        <Card className="flex items-center gap-3 p-4" role="status">
          <Loader2 className="size-5 animate-spin text-primary" aria-hidden="true" />
          Bringing in your rows… You can leave this page; we'll let you know when it's done.
        </Card>
      ) : imp.status === 'done' ? (
        <Result imp={imp} />
      ) : (
        <Draft imp={imp} />
      )}
    </div>
  )
}

function Result({ imp }: { imp: ImportDetail }) {
  const { workspace, tables } = useWorkspace()
  const report = imp.report
  const table = tables.find((t) => t.id === imp.table_id)
  if (!report) return null
  const left = report.skipped + report.duplicates
  return (
    <div className="flex flex-col gap-4">
      <Card className="flex flex-col gap-2 p-4">
        <p className="flex items-center gap-2 font-medium">
          <CheckCircle2 className="size-5 text-success" aria-hidden="true" />
          {report.added.toLocaleString()} {report.added === 1 ? 'record' : 'records'} added to {imp.table_label}
        </p>
        <ul className="ml-7 list-disc text-sm text-text-secondary">
          <li>{report.rows.toLocaleString()} rows read from the file.</li>
          {report.new_linked > 0 && <li>{report.new_linked.toLocaleString()} new linked records (for example new customers).</li>}
          {report.duplicates > 0 && <li>{report.duplicates.toLocaleString()} rows were already in {imp.table_label}, so they were left out.</li>}
          {report.skipped > 0 && <li>{report.skipped.toLocaleString()} rows were left out.</li>}
        </ul>
        {table && (
          <div>
            <Link to={`/w/${workspace.slug}/tables/${table.key}`} className="text-sm font-medium text-primary hover:underline">
              Open {table.label}
            </Link>
          </div>
        )}
      </Card>
      {report.problems.length > 0 && (
        <Card className="p-4">
          <h2 className="font-medium">Rows that couldn't be saved</h2>
          <p className="text-sm text-text-secondary">
            {left > report.problems.length ? `The first ${report.problems.length} are listed. ` : ''}Fix them in your file and add it again, or add them by hand.
          </p>
          <ul className="mt-2 flex flex-col divide-y text-sm">
            {report.problems.map((p, i) => (
              <li key={i} className="py-2">
                {p.row ? `Row ${p.row}: ` : ''}
                {p.message}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  )
}

function Draft({ imp }: { imp: ImportDetail }) {
  const { workspace } = useWorkspace()
  const update = useUpdateImport(workspace.id, imp.id)
  const decide = useDecideImport(workspace.id, imp.id)
  const run = useRunImport(workspace.id, imp.id)
  const discard = useDiscardImport(workspace.id)
  const toast = useToast()
  const navigate = useNavigate()
  const onError = (e: unknown) => toast(errorMessage(e))
  const decideAll = (decisions: Decision[]) => decide.mutate(decisions, { onError })
  const busy = update.isPending || decide.isPending || run.isPending
  const readable = imp.sheets.length > 0

  const setColumn = (header: string, fieldId: string) => {
    const columns: Record<string, string> = {}
    for (const c of imp.columns) if (c.field_id && c.header !== header) columns[c.header] = c.field_id
    if (fieldId) {
      for (const [h, f] of Object.entries(columns)) if (f === fieldId) delete columns[h]
      columns[header] = fieldId
    }
    update.mutate({ columns }, { onError })
  }
  const ready = imp.counts.ready + imp.counts.new_linked

  return (
    <div className="flex flex-col gap-4">
      {imp.error && (
        <Card className="flex items-start gap-2 border-danger/40 p-4 text-danger" role="alert">
          <AlertTriangle className="mt-0.5 size-5 shrink-0" aria-hidden="true" /> {imp.error}
        </Card>
      )}

      {readable && (
        <Card className="grid gap-4 p-4 sm:grid-cols-2">
          {imp.sheets.length > 1 && (
            <div className="flex flex-col gap-1">
              <Label htmlFor="import-sheet">Sheet</Label>
              <Select id="import-sheet" value={imp.sheet} disabled={busy} onChange={(e) => update.mutate({ sheet: e.target.value }, { onError })}>
                {imp.sheets.map((s) => (
                  <option key={s.name} value={s.name}>
                    {s.name} ({s.row_count.toLocaleString()} rows)
                  </option>
                ))}
              </Select>
            </div>
          )}
          <div className="flex flex-col gap-1">
            <Label htmlFor="import-table">Bring the rows into</Label>
            <Select id="import-table" value={imp.table_id} disabled={busy} onChange={(e) => update.mutate({ table_id: e.target.value }, { onError })}>
              {!imp.table_id && <option value="">Pick a table…</option>}
              {imp.tables.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </Select>
          </div>
        </Card>
      )}

      {imp.table_id && imp.columns.length > 0 && (
        <Card className="p-4">
          <h2 className="font-medium">Which column fills which field</h2>
          <p className="text-sm text-text-secondary">We matched them by name. Change any that are wrong; columns set to “Leave out” aren't brought in.</p>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-text-secondary">
                  <th className="py-2 pr-3 font-medium">Column in your file</th>
                  <th className="py-2 pr-3 font-medium">Examples</th>
                  <th className="py-2 font-medium">Field in {imp.table_label}</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {imp.columns.map((c) => (
                  <tr key={c.header}>
                    <td className="py-2 pr-3 font-medium">{c.header}</td>
                    <td className="max-w-56 truncate py-2 pr-3 text-text-secondary">{c.samples.join(', ')}</td>
                    <td className="py-2">
                      <Select aria-label={`Field for ${c.header}`} value={c.field_id} disabled={busy} className="sm:w-56" onChange={(e) => setColumn(c.header, e.target.value)}>
                        <option value="">Leave out</option>
                        {imp.fields.map((f) => (
                          <option key={f.id} value={f.id}>
                            {f.label}
                            {f.required ? ' (needed)' : ''}
                          </option>
                        ))}
                      </Select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {imp.missing_required.length > 0 && (
            <p className="mt-3 flex items-center gap-2 text-sm text-warning-text" role="alert">
              <AlertTriangle className="size-4" aria-hidden="true" />
              Every {imp.table_label.toLowerCase()} record needs {imp.missing_required.join(', ')}. Pick the column that has {imp.missing_required.length === 1 ? 'it' : 'them'}.
            </p>
          )}
        </Card>
      )}

      {imp.groups.length > 0 && (
        <section aria-labelledby="import-checks" className="flex flex-col gap-3">
          <h2 id="import-checks" className="text-lg font-semibold">
            Things to decide
          </h2>
          {imp.groups.map((g) => (
            <Group key={`${g.kind}:${g.group_key}`} group={g} decide={decideAll} pending={busy} />
          ))}
        </section>
      )}

      {imp.assumptions.length > 0 && <Assumptions items={imp.assumptions} decide={decideAll} pending={busy} />}

      {imp.preview.rows.length > 0 && (
        <Card className="p-4">
          <h2 className="font-medium">The first rows</h2>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-text-secondary">
                  <th className="py-2 pr-3 font-medium">Row</th>
                  {imp.preview.columns.map((c) => (
                    <th key={c} className="py-2 pr-3 font-medium whitespace-nowrap">
                      {c}
                    </th>
                  ))}
                  <th className="py-2 font-medium" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {imp.preview.rows.map((r) => (
                  <tr key={r.row}>
                    <td className="py-2 pr-3 text-text-secondary">{r.row}</td>
                    {r.cells.map((cell, i) => (
                      <td key={i} className="max-w-48 truncate py-2 pr-3">
                        {cell}
                      </td>
                    ))}
                    <td className="py-2">
                      <Badge tone={STATE[r.state].tone}>{STATE[r.state].label}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <Card className="flex flex-wrap items-center gap-3 p-4">
        <div className="min-w-0 flex-1 text-sm">
          {imp.table_id ? (
            <>
              <p className="font-medium">
                {imp.counts.ready.toLocaleString()} of {imp.counts.rows.toLocaleString()} rows ready for {imp.table_label}
              </p>
              <p className="text-text-secondary">
                {[
                  imp.counts.new_linked ? `${imp.counts.new_linked} new linked records` : '',
                  imp.counts.duplicates ? `${imp.counts.duplicates} already there` : '',
                  imp.counts.skipped ? `${imp.counts.skipped} left out` : '',
                  imp.counts.open ? `${imp.counts.open} to decide` : '',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </>
          ) : (
            readable && <p className="text-text-secondary">Pick the table these rows belong to.</p>
          )}
        </div>
        <Button
          variant="ghost"
          disabled={discard.isPending}
          onClick={() => discard.mutate(imp.id, { onSuccess: () => navigate(`/w/${workspace.slug}/imports`), onError })}
        >
          <Trash2 /> Discard
        </Button>
        {readable && (
          <Button disabled={!imp.can_run || busy} onClick={() => run.mutate(undefined, { onError })}>
            {run.isPending ? <Loader2 className="animate-spin" /> : <Check />} Import {ready.toLocaleString()} {ready === 1 ? 'record' : 'records'}
          </Button>
        )}
      </Card>
    </div>
  )
}

function Group({ group, decide, pending }: { group: ImportDetail['groups'][number]; decide: (d: Decision[]) => void; pending: boolean }) {
  const [all, setAll] = useState(false)
  const oneQuestion = group.kind === 'ambiguous_date'
  const items = all ? group.items : group.items.slice(0, SHOWN)
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium">{group.title}</h3>
        {group.open > 0 ? <Badge tone="warning">{group.open} to decide</Badge> : <Badge tone="success">Done</Badge>}
        <span className="text-sm text-text-secondary">of {group.total}</span>
      </div>
      {group.open > 0 && group.choices.length > 0 && group.total > 1 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-md bg-canvas p-3">
          <span className="text-sm text-text-secondary">For all of these:</span>
          {group.choices.map((choice) => (
            <Button key={choice} size="sm" variant="outline" disabled={pending} onClick={() => decide([{ group: { kind: group.kind, group_key: group.group_key }, choice }])}>
              {choiceLabel(choice, group.items[0])}
            </Button>
          ))}
        </div>
      )}
      <ul className="mt-3 flex flex-col divide-y">
        {(oneQuestion ? items.slice(0, 1) : items).map((item) => (
          <ItemRow key={item.id} item={item} decide={decide} pending={pending} />
        ))}
      </ul>
      {!oneQuestion && group.items.length > SHOWN && (
        <Button variant="link" size="sm" className="px-0" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${group.items.length}`}
        </Button>
      )}
    </Card>
  )
}

function Assumptions({ items, decide, pending }: { items: ImportItem[]; decide: (d: Decision[]) => void; pending: boolean }) {
  return (
    <Card className="p-4">
      <h2 className="font-medium">What we assumed</h2>
      <ul className="flex flex-col divide-y">
        {items.map((item) => {
          const undone = item.status === 'resolved' && item.resolution?.choice === 'undo'
          return (
            <li key={item.id} className="flex flex-wrap items-center gap-2 py-3">
              <p className={`min-w-0 flex-1 ${undone ? 'text-text-secondary line-through' : ''}`}>{item.message}</p>
              {undone ? (
                <Button variant="ghost" size="sm" disabled={pending} onClick={() => decide([{ item: item.id, choice: 'reopen' }])}>
                  Redo
                </Button>
              ) : (
                item.choices.includes('undo') && (
                  <Button variant="outline" size="sm" disabled={pending} onClick={() => decide([{ item: item.id, choice: 'undo' }])}>
                    {item.kind === 'already_exists' ? 'Add them anyway' : 'Undo'}
                  </Button>
                )
              )}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}
