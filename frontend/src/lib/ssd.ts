import type { components } from '@/api/types'

import { formatDate } from './format'

export type SSD = components['schemas']['SSD']
export type Table = components['schemas']['Table']
export type FieldDef = components['schemas']['FieldDef']
export type Relationship = components['schemas']['Relationship']
export type Values = Record<string, unknown>

export function tableByKey(ssd: SSD, key: string): Table | undefined {
  return ssd.tables.find((t) => t.key === key)
}

export function tableById(ssd: SSD, id: string): Table | undefined {
  return ssd.tables.find((t) => t.id === id)
}

export function titleField(table: Table): FieldDef | undefined {
  return table.fields.find((f) => f.display_role === 'title')
}

/** The relationship a reference field belongs to. */
export function relationshipFor(ssd: SSD, fieldId: string): Relationship | undefined {
  return ssd.relationships?.find((r) => r.from_field === fieldId)
}

/** A record's lines (ADR-31), such as a sale's items: entered inside it, deleted with it. */
export function lineRelationships(ssd: SSD, tableId: string): Relationship[] {
  return (ssd.relationships ?? []).filter((r) => r.to_table === tableId && r.lines)
}

/** Relationships whose links point at records of this table ("sales for this customer"). */
export function incomingRelationships(ssd: SSD, tableId: string): Relationship[] {
  return (ssd.relationships ?? []).filter((r) => r.to_table === tableId)
}

/** A record's name in lists and link pickers: its title field, else a short fallback. */
export function recordTitle(table: Table, values: Values, id?: string): string {
  const title = titleField(table)
  const value = title ? values[title.id] : undefined
  if (typeof value === 'string' && value.trim()) return value
  const singular = singularLabel(table)
  // No title field (a sale, a payment): name it by its date when it has one.
  const dateField = table.fields.find((f) => f.display_role === 'date' && f.type === 'date')
  const date = dateField ? values[dateField.id] : undefined
  if (typeof date === 'string' && date) return `${singular} on ${formatDate(date)}`
  return id ? `${singular} ${id.slice(-6)}` : singular
}

/** "Sales" -> "sale", for phrases such as "New sale" and "3 sales". */
export function singularLabel(table: Table): string {
  return table.label.replace(/ies$/, 'y').replace(/s$/, '')
}

/**
 * A live worked-out field: "In stock" (ADR-29), a line total or a customer's lifetime spend
 * (ADR-32). Worked out by the server whenever it is read, never typed in.
 */
export function isWorkedOut(field: FieldDef): boolean {
  return field.balance != null || field.rule?.kind === 'formula' || field.rule?.kind === 'total'
}

/** A filled-in field (ADR-32): worked out as the record is typed in, then kept; it can be changed. */
export function isFilled(field: FieldDef): boolean {
  return field.rule?.kind === 'fill'
}

/** Fields a person types into (not worked out live, not numbered by the server). */
export function typedFields(table: Table): FieldDef[] {
  return table.fields.filter((f) => !isWorkedOut(f) && !f.generated)
}

/** The fields a worked-out field starts from (the stock count), keyed to the worked-out field. */
export function countFields(table: Table): Map<string, FieldDef> {
  const counts = new Map<string, FieldDef>()
  for (const f of table.fields) if (f.balance) counts.set(f.balance.start, f)
  return counts
}

/**
 * A record's values for its edit form. The stock count starts at what is in stock now, so
 * saving without touching it changes nothing, and typing a counted number starts again
 * from that number. Stock can't be below the count's minimum on a shelf, so it's clamped.
 */
export function valuesForEdit(table: Table, values: Values): Values {
  const out = { ...values }
  for (const [startId, worked] of countFields(table)) {
    const current = values[worked.id]
    if (current === null || current === undefined) continue
    const start = table.fields.find((f) => f.id === startId)
    const min = start?.min_value
    const below = min != null && Number(String(current)) < Number(min)
    out[startId] = below ? (start?.type === 'integer' ? Number(min) : min) : current
  }
  return out
}
