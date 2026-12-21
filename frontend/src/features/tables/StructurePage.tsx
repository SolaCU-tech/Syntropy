import { ChevronLeft } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { useRestructure, type ChangeTo, type Proposal, type Restructure } from '@/api/changes'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card, EmptyState, Input, PageHeader, Select } from '@/components/ui/field'
import { SuggestionCard } from '@/features/suggestions/SuggestionCard'
import { useWorkspace } from '@/features/workspace/context'
import type { FieldDef, Table } from '@/lib/ssd'
import { canManageMembers } from '@/lib/roles'

import { useRouteTable } from './useTable'

const TYPE_WORDS: Record<string, string> = {
  text: 'Text',
  integer: 'Whole number',
  decimal: 'Number',
  money: 'Money',
  date: 'Date',
  boolean: 'Yes or no',
  enum: 'List of choices',
  reference: 'Link',
  datetime: 'Date and time',
}

// The same list the backend allows (apps/changes/restructure.py ALLOWED).
const ALLOWED: Record<string, ChangeTo[]> = {
  text: ['integer', 'decimal', 'money', 'date', 'boolean'],
  integer: ['text', 'decimal', 'money'],
  decimal: ['text', 'integer', 'money'],
  money: ['text', 'integer', 'decimal'],
  date: ['text'],
  boolean: ['text'],
  enum: ['text'],
}

function kindOf(f: FieldDef): string {
  return f.type === 'decimal' && f.display_role === 'money' ? 'money' : f.type
}

function workedOut(f: FieldDef): boolean {
  return Boolean(f.rule || f.balance || f.generated)
}

/** "Change structure" in a table's settings (Phase 7): rename, retire, change a type, move or
 * split fields. Each makes a suggestion with a preview of every record it touches; the owner
 * approves it, and it can be undone. */
export function StructurePage() {
  const table = useRouteTable()
  const { workspace } = useWorkspace()
  if (!table) return <EmptyState title="We couldn't find that table" />
  if (!canManageMembers(workspace.role)) return <EmptyState title="Only owners and admins can change a table's structure" />
  return <StructureInner key={table.id} table={table} />
}

type Mode = { kind: 'rename' | 'retire' | 'type'; field?: FieldDef } | { kind: 'move' | 'split' } | null

function StructureInner({ table }: { table: Table }) {
  const { workspace, ssd } = useWorkspace()
  const [mode, setMode] = useState<Mode>(null)
  const [made, setMade] = useState<Proposal | null>(null)
  const propose = useRestructure(workspace.id)
  const links = ssd.relationships?.filter((r) => r.from_table === table.id && (r.cardinality ?? 'many_to_one') === 'many_to_one') ?? []
  const back = `/w/${workspace.slug}/tables/${table.key}`

  const send = (op: Restructure) =>
    propose.mutate(op, {
      onSuccess: (p) => {
        setMade(p)
        setMode(null)
      },
    })

  return (
    <div className="flex flex-col gap-4">
      <Link to={back} className="flex items-center gap-1 text-sm text-text-secondary hover:text-primary">
        <ChevronLeft className="size-4" aria-hidden="true" /> {table.label}
      </Link>
      <PageHeader
        title={`Change the structure of ${table.label}`}
        description="Each change is checked against every record first, shown with what it does, and only made once the owner approves it. It can be undone."
      />
      {made && (
        <div className="flex flex-col gap-2">
          <p className="text-sm font-medium">Your change is ready to check:</p>
          <SuggestionCard proposal={made} />
        </div>
      )}
      {propose.error && (
        <Card role="alert" className="border-danger p-4 text-sm">
          {errorMessage(propose.error)}
        </Card>
      )}
      <Card className="p-0">
        <div className="flex flex-wrap items-center gap-2 border-b p-4">
          <h2 className="flex-1 font-semibold">Fields</h2>
          <Button variant="outline" size="sm" onClick={() => setMode({ kind: 'rename' })}>
            Rename the table
          </Button>
          {links.length > 0 && (
            <Button variant="outline" size="sm" onClick={() => setMode({ kind: 'move' })}>
              Move fields to a linked table
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => setMode({ kind: 'split' })}>
            Split fields into a new table
          </Button>
        </div>
        <ul className="flex flex-col divide-y">
          {table.fields.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center gap-2 p-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{f.label}</p>
                <p className="text-xs text-text-secondary">
                  {TYPE_WORDS[kindOf(f)] ?? f.type}
                  {f.display_role === 'title' ? ' · names each record' : ''}
                  {workedOut(f) ? ' · worked out' : ''}
                </p>
              </div>
              <Button variant="ghost" size="sm" onClick={() => setMode({ kind: 'rename', field: f })}>
                Rename
              </Button>
              {!workedOut(f) && f.display_role !== 'title' && ALLOWED[kindOf(f)] && (
                <Button variant="ghost" size="sm" onClick={() => setMode({ kind: 'type', field: f })}>
                  Change type
                </Button>
              )}
              {f.display_role !== 'title' && (
                <Button variant="ghost" size="sm" onClick={() => setMode({ kind: 'retire', field: f })}>
                  Retire
                </Button>
              )}
            </li>
          ))}
        </ul>
      </Card>
      {mode && (
        <Card className="p-4">
          <ModeForm table={table} mode={mode} links={links.map((r) => r.from_field)} busy={propose.isPending} onSend={send} onCancel={() => setMode(null)} />
        </Card>
      )}
    </div>
  )
}

function ModeForm({
  table,
  mode,
  links,
  busy,
  onSend,
  onCancel,
}: {
  table: Table
  mode: NonNullable<Mode>
  links: string[]
  busy: boolean
  onSend: (op: Restructure) => void
  onCancel: () => void
}) {
  const { ssd } = useWorkspace()
  const field = 'field' in mode ? mode.field : undefined
  const [label, setLabel] = useState(field?.label ?? (mode.kind === 'rename' ? table.label : ''))
  const [to, setTo] = useState<ChangeTo | ''>('')
  const [via, setVia] = useState(links[0] ?? '')
  const [picked, setPicked] = useState<string[]>([])
  const [title, setTitle] = useState('')
  const movable = table.fields.filter((f) => f.type !== 'reference' && !workedOut(f) && f.display_role !== 'title' && f.id !== via)
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const target = (id: string) => {
    const rel = ssd.relationships?.find((r) => r.from_table === table.id && r.from_field === id)
    return ssd.tables.find((t) => t.id === rel?.to_table)?.label ?? ''
  }

  const actions = (op: Restructure | null, text: string) => (
    <div className="flex gap-2">
      <Button disabled={!op || busy} onClick={() => op && onSend(op)}>
        {busy ? 'Checking your records…' : text}
      </Button>
      <Button variant="ghost" onClick={onCancel}>
        Cancel
      </Button>
    </div>
  )

  if (mode.kind === 'rename') {
    const op: Restructure | null = label.trim() ? { op: 'rename', table: table.id, ...(field ? { field: field.id } : {}), label: label.trim() } : null
    return (
      <div className="flex flex-col gap-3">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">{field ? `New name for ${field.label}` : `New name for ${table.label}`}</span>
          <Input value={label} onChange={(e) => setLabel(e.target.value)} />
        </label>
        {actions(op, 'Check the rename')}
      </div>
    )
  }
  if (mode.kind === 'retire' && field) {
    return (
      <div className="flex flex-col gap-3">
        <p className="text-sm">
          {field.label} will leave the forms, the table and new imports. The values already typed are kept with the change, so undo brings them back.
        </p>
        {actions({ op: 'retire_field', table: table.id, field: field.id }, `Check retiring ${field.label}`)}
      </div>
    )
  }
  if (mode.kind === 'type' && field) {
    return (
      <div className="flex flex-col gap-3">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Make {field.label}</span>
          <Select value={to} onChange={(e) => setTo(e.target.value as ChangeTo)}>
            <option value="">Choose a type</option>
            {(ALLOWED[kindOf(field)] ?? []).map((t) => (
              <option key={t} value={t}>
                {TYPE_WORDS[t]}
              </option>
            ))}
          </Select>
        </label>
        <p className="text-sm text-text-secondary">Every value must convert; nothing is rounded or guessed. If some can't, you'll see which.</p>
        {actions(to ? { op: 'change_type', table: table.id, field: field.id, to } : null, 'Check the change')}
      </div>
    )
  }
  const fieldBoxes = (
    <fieldset className="flex flex-col gap-1 text-sm">
      <legend className="mb-1 font-medium">Fields</legend>
      {movable.map((f) => (
        <label key={f.id} className="flex items-center gap-2">
          <input type="checkbox" checked={picked.includes(f.id)} onChange={() => toggle(f.id)} /> {f.label}
        </label>
      ))}
    </fieldset>
  )
  if (mode.kind === 'move') {
    const fields = picked.filter((id) => id !== via)
    return (
      <div className="flex flex-col gap-3">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Move to the record linked by</span>
          <Select value={via} onChange={(e) => setVia(e.target.value)}>
            {links.map((id) => (
              <option key={id} value={id}>
                {table.fields.find((f) => f.id === id)?.label} ({target(id)})
              </option>
            ))}
          </Select>
        </label>
        {fieldBoxes}
        <p className="text-sm text-text-secondary">Each linked record gets the value its records share. Records that disagree are shown to you first.</p>
        {actions(fields.length ? { op: 'move_fields', table: table.id, fields, via } : null, 'Check the move')}
      </div>
    )
  }
  const titles = movable.filter((f) => picked.includes(f.id) && f.type === 'text')
  const chosenTitle = titles.some((f) => f.id === title) ? title : (titles[0]?.id ?? '')
  const op: Restructure | null =
    picked.length && chosenTitle && label.trim() ? { op: 'split_table', table: table.id, fields: picked, title: chosenTitle, label: label.trim() } : null
  return (
    <div className="flex flex-col gap-3">
      <label className="flex flex-col gap-1.5 text-sm">
        <span className="font-medium">Name of the new table</span>
        <Input value={label} placeholder="For example Suppliers" onChange={(e) => setLabel(e.target.value)} />
      </label>
      {fieldBoxes}
      <label className="flex flex-col gap-1.5 text-sm">
        <span className="font-medium">The field that names each new record</span>
        <Select value={chosenTitle} onChange={(e) => setTitle(e.target.value)} disabled={!titles.length}>
          {titles.length === 0 && <option value="">Pick a text field above</option>}
          {titles.map((f) => (
            <option key={f.id} value={f.id}>
              {f.label}
            </option>
          ))}
        </Select>
      </label>
      {actions(op, 'Check the split')}
    </div>
  )
}
