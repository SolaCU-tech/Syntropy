import { ArrowRight, Pencil, X } from 'lucide-react'
import { useState } from 'react'

import { errorMessage, useEditStructure, type Review, type ReviewTable } from '@/api/setup'
import { TableIcon } from '@/components/table-icon'
import { Button } from '@/components/ui/button'
import { Badge, Card, Input, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'

import { draftOf, EDITABLE_TYPES, operationsFor, TYPE_WORDS, type Draft } from './structure-ops'

export function Structure({ ws, review, technical }: { ws: string; review: Review; technical: boolean }) {
  const linksFrom = (id: string) => review.relationships.filter((r) => r.from_table === id)
  return (
    <div className="flex flex-col gap-3">
      {review.tables.map((table) => (
        <TableCard key={table.id} ws={ws} table={table} technical={technical} links={linksFrom(table.id)} />
      ))}
      {review.relationships.length > 0 && (
        <Card className="p-4">
          <h3 className="mb-2 font-medium">How your tables connect</h3>
          <ul className="flex flex-col gap-2">
            {review.relationships.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-medium">{r.from_label}</span>
                <ArrowRight className="size-4 text-text-muted" aria-hidden="true" />
                <span className="font-medium">{r.to_label}</span>
                <span className="text-text-secondary">{r.sentence}</span>
                {technical && (
                  <Badge>
                    {r.field_label} · {r.cardinality.replace(/_/g, ' ')} · {r.optional ? 'optional' : 'required'} · on delete {r.on_delete}
                  </Badge>
                )}
                <RejectLink ws={ws} id={r.id} label={`${r.from_label} to ${r.to_label}`} />
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  )
}

function RejectLink({ ws, id, label }: { ws: string; id: string; label: string }) {
  const edit = useEditStructure(ws)
  const toast = useToast()
  return (
    <Button
      variant="ghost"
      size="sm"
      className="ml-auto"
      disabled={edit.isPending}
      aria-label={`Remove the link from ${label}`}
      onClick={() => edit.mutate([{ op: 'reject_link', relationship_id: id }], { onError: (e) => toast(errorMessage(e)) })}
    >
      <X /> Not linked
    </Button>
  )
}

function TableCard({ ws, table, technical, links }: { ws: string; table: ReviewTable; technical: boolean; links: Review['relationships'] }) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const edit = useEditStructure(ws)
  const toast = useToast()
  const linkFields = new Set(links.map((l) => l.from_field))

  const save = () => {
    if (!draft) return
    const ops = operationsFor(table, draft)
    if (ops.length === 0) return setDraft(null)
    edit.mutate(ops, { onSuccess: () => setDraft(null), onError: (e) => toast(errorMessage(e)) })
  }
  const setField = (id: string, patch: Partial<Draft['fields'][string]>) =>
    setDraft((d) => (d ? { ...d, fields: { ...d.fields, [id]: { ...d.fields[id], ...patch } } } : d))

  return (
    <Card className="p-4">
      <div className="flex items-start gap-3">
        <TableIcon name={table.icon ?? undefined} className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="min-w-0 flex-1">
          {draft ? (
            <Input aria-label="Table name" value={draft.label} maxLength={120} onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
          ) : (
            <h3 className="font-medium">
              {table.label} {technical && <code className="ml-1 font-mono text-xs text-text-secondary">{table.key}</code>}
            </h3>
          )}
          <p className="text-sm text-text-secondary">{table.sentence}</p>
        </div>
        {!draft && (
          <Button variant="ghost" size="sm" onClick={() => setDraft(draftOf(table))} aria-label={`Edit ${table.label}`}>
            <Pencil /> Edit
          </Button>
        )}
      </div>

      {(technical || draft) && (
        <ul className="mt-3 flex flex-col divide-y rounded-md border">
          {table.fields.map((f) => {
            const d = draft?.fields[f.id]
            const editableType = EDITABLE_TYPES.some((t) => t.value === f.type) && !linkFields.has(f.id)
            return (
              <li key={f.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
                {d ? (
                  <>
                    <Input aria-label={`Name of ${f.label}`} className="sm:w-48" value={d.label} maxLength={120} onChange={(e) => setField(f.id, { label: e.target.value })} />
                    {editableType ? (
                      <Select aria-label={`Type of ${f.label}`} className="sm:w-40" value={d.type} onChange={(e) => setField(f.id, { type: e.target.value })}>
                        {EDITABLE_TYPES.map((t) => (
                          <option key={t.value} value={t.value}>
                            {t.label}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <span className="text-text-secondary">{TYPE_WORDS[f.type] ?? f.type}</span>
                    )}
                    <label className="flex min-h-11 items-center gap-1.5 sm:min-h-0">
                      <input type="checkbox" className="size-4 accent-primary" checked={d.required} onChange={(e) => setField(f.id, { required: e.target.checked })} />
                      Required
                    </label>
                    {d.type === 'enum' && (
                      <Input
                        aria-label={`Choices for ${f.label}`}
                        placeholder="Choices, separated by commas"
                        value={d.options}
                        onChange={(e) => setField(f.id, { options: e.target.value })}
                      />
                    )}
                  </>
                ) : (
                  <>
                    <span className="font-medium">{f.label}</span>
                    <span className="text-text-secondary">{TYPE_WORDS[f.type] ?? f.type}</span>
                    {f.required && <Badge>Required</Badge>}
                    {f.unique && <Badge>Unique</Badge>}
                    {f.display_role === 'title' && <Badge tone="primary">Title</Badge>}
                    {f.options.length > 0 && <span className="text-text-secondary">{f.options.join(', ')}</span>}
                    <span className="ml-auto font-mono text-xs text-text-muted">
                      {f.key}
                      {f.source_column && ` ← ${f.source_column}`}
                    </span>
                  </>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {draft && (
        <div className="mt-3 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setDraft(null)} disabled={edit.isPending}>
            Cancel
          </Button>
          <Button onClick={save} disabled={edit.isPending}>
            Save changes
          </Button>
        </div>
      )}
    </Card>
  )
}
