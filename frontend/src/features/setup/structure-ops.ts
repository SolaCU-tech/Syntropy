import type { ReviewTable, StructureOperation } from '@/api/setup'

/** The types an owner may switch a field to on the review screen (the backend checks again). */
export const EDITABLE_TYPES: { value: string; label: string }[] = [
  { value: 'text', label: 'Text' },
  { value: 'integer', label: 'Whole number' },
  { value: 'decimal', label: 'Number' },
  { value: 'money', label: 'Money' },
  { value: 'boolean', label: 'Yes or no' },
  { value: 'date', label: 'Date' },
  { value: 'enum', label: 'Choice list' },
]
export const TYPE_WORDS: Record<string, string> = {
  ...Object.fromEntries(EDITABLE_TYPES.map((t) => [t.value, t.label])),
  datetime: 'Date and time',
  link: 'Link',
  reference: 'Link to another table',
}

export type Draft = { label: string; fields: Record<string, { label: string; type: string; required: boolean; options: string }> }

export function draftOf(table: ReviewTable): Draft {
  return {
    label: table.label,
    fields: Object.fromEntries(
      table.fields.map((f) => [f.id, { label: f.label, type: f.type, required: f.required, options: f.options.join(', ') }]),
    ),
  }
}

/** The structure operations that turn the table into the draft. */
export function operationsFor(table: ReviewTable, draft: Draft): StructureOperation[] {
  const ops: StructureOperation[] = []
  if (draft.label.trim() && draft.label.trim() !== table.label) ops.push({ op: 'rename_table', table_id: table.id, label: draft.label.trim() })
  for (const f of table.fields) {
    const d = draft.fields[f.id]
    if (!d) continue
    if (d.label.trim() && d.label.trim() !== f.label) ops.push({ op: 'rename_field', field_id: f.id, label: d.label.trim() })
    if (d.type !== f.type) ops.push({ op: 'change_type', field_id: f.id, type: d.type })
    if (d.required !== f.required) ops.push({ op: 'set_required', field_id: f.id, required: d.required })
    const options = d.options
      .split(',')
      .map((o) => o.trim())
      .filter(Boolean)
    if (d.type === 'enum' && options.join('|') !== f.options.join('|')) ops.push({ op: 'set_options', field_id: f.id, options })
  }
  return ops
}

