/**
 * Helpers for showing a query result (spec section 10): formatting cells by column type,
 * choosing a chart, and turning a row back into the table filter that lists its records.
 */
import type { Period, QueryColumn, QueryResult } from '@/api/reports'
import { OPERATORS, type Filter } from '@/features/tables/filters'
import { formatDate, formatDateTime, formatDecimal, formatMoney, formatPercent } from '@/lib/format'
import { tableById, type SSD } from '@/lib/ssd'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export type Ref = { field: string; via?: string[] }
type Condition = Ref & { op: string; value?: unknown }
// Related-record conditions (ADR-33) can't become a table filter, so drill-down skips them.
type RelatedCondition = { related: unknown; has: string }
type Where = { all?: (Condition | RelatedCondition | Where)[]; any?: (Condition | RelatedCondition | Where)[] }
type GroupBy = Ref & { bucket?: string | null }
export type QueryAst = { table: string; where?: Where; group_by?: GroupBy[]; measures?: unknown[]; select?: Ref[]; related?: unknown[] }

/** A date bucket's label: "Mar 2026", "Q1 2026", "2026", or the day. */
export function formatBucket(value: string, bucket: string | null): string {
  const [y, m] = value.split('-').map(Number)
  if (!y || !m) return value
  switch (bucket) {
    case 'year':
      return String(y)
    case 'quarter':
      return `Q${Math.floor((m - 1) / 3) + 1} ${y}`
    case 'month':
      return `${MONTHS[m - 1]} ${y}`
    case 'week':
      return `Week of ${formatDate(value)}`
    default:
      return formatDate(value)
  }
}

function isBlank(value: unknown): boolean {
  if (value === null || value === undefined || value === '') return true
  return typeof value === 'object' && value !== null && 'id' in value && !(value as { id: unknown }).id
}

/** Grouping columns where every row is empty: the whole answer would sit under "(none)",
 * which says nothing about the groups. Ask and reports flag it instead of showing it plainly. */
export function emptyGroups(result: QueryResult): QueryColumn[] {
  if (!result.rows.length) return []
  return result.columns.filter((c) => c.role === 'dimension' && result.rows.every((row) => isBlank(row[c.key])))
}

/** Plain text for one cell. Money and decimals stay strings until formatted (ADR-25). */
export function formatCell(column: QueryColumn, value: unknown, ssd?: SSD): string {
  if (value === null || value === undefined || value === '') return column.role === 'measure' ? '0' : '(none)'
  switch (column.type) {
    case 'money':
      return formatMoney(String(value), column.currency ?? 'NGN')
    case 'percent':
      return formatPercent(String(value), column.scale ?? 4)
    case 'count':
    case 'integer':
      return new Intl.NumberFormat('en-NG').format(Number(value))
    case 'decimal': {
      // A percent field (stored as a fraction) stays a percent through sums and averages.
      const field = ssd && column.table_id ? tableById(ssd, column.table_id)?.fields.find((f) => f.id === column.field_id) : undefined
      if (field?.display_format === 'percent') return formatPercent(String(value), column.scale ?? field.scale ?? 4)
      return formatDecimal(String(value), column.scale ?? 2)
    }
    case 'period':
      return formatBucket(String(value), column.bucket)
    case 'date':
      return formatDate(String(value))
    case 'datetime':
      return formatDateTime(String(value))
    case 'boolean':
      return value ? 'Yes' : 'No'
    case 'reference':
      return (value as { title?: string | null }).title || 'Untitled'
    case 'enum': {
      const field = ssd && column.table_id ? tableById(ssd, column.table_id)?.fields.find((f) => f.id === column.field_id) : undefined
      return field?.options?.find((o) => o.key === value)?.label ?? String(value)
    }
    default:
      return String(value)
  }
}

/** A number for the chart scale only; displayed values always go through formatCell. */
export function toNumber(value: unknown): number {
  const n = Number(value ?? 0)
  return Number.isFinite(n) ? n : 0
}

const compact = new Intl.NumberFormat('en-NG', { notation: 'compact', maximumFractionDigits: 1 })

/** Short axis labels: ₦1.2M, 3.4K. */
export function formatAxis(column: QueryColumn, value: number): string {
  if (column.type === 'money') {
    const symbol = new Intl.NumberFormat('en-NG', { style: 'currency', currency: column.currency ?? 'NGN' })
      .formatToParts(0)
      .find((p) => p.type === 'currency')?.value
    return `${symbol ?? ''}${compact.format(value)}`
  }
  return compact.format(value)
}

export type ChartKind = 'line' | 'bar' | 'number' | 'table'

/**
 * The chart that suits the result: one number for a single total, a line over date buckets,
 * bars for categories, and a table for record lists or several groupings.
 */
export function chartFor(result: QueryResult, preferred: string = 'auto'): ChartKind {
  const dims = result.columns.filter((c) => c.role === 'dimension')
  const measures = result.columns.filter((c) => c.role === 'measure')
  const fields = result.columns.filter((c) => c.role === 'field')
  if (fields.length || !measures.length) return 'table'
  if (!dims.length) return preferred === 'table' ? 'table' : 'number'
  if (preferred === 'table' || preferred === 'number') return 'table'
  if (dims.length > 1) return 'table'
  if (preferred === 'line' || preferred === 'bar') return preferred
  return dims[0].type === 'period' ? 'line' : 'bar'
}

/** Percent change, or null when there's nothing to compare with. */
export function percentChange(now: unknown, before: unknown): number | null {
  const a = toNumber(now)
  const b = toNumber(before)
  if (before === null || before === undefined || b === 0) return null
  return ((a - b) / Math.abs(b)) * 100
}

function nextBucket(start: string, bucket: string): string {
  const [y, m, d] = start.split('-').map(Number)
  const date = new Date(Date.UTC(y, m - 1, d))
  if (bucket === 'day') date.setUTCDate(date.getUTCDate() + 1)
  else if (bucket === 'week') date.setUTCDate(date.getUTCDate() + 7)
  else if (bucket === 'month') date.setUTCMonth(date.getUTCMonth() + 1)
  else if (bucket === 'quarter') date.setUTCMonth(date.getUTCMonth() + 3)
  else date.setUTCFullYear(date.getUTCFullYear() + 1)
  return date.toISOString().slice(0, 10)
}

function dayAfter(day: string): string {
  return nextBucket(day, 'day')
}

/**
 * The table-view link that lists the records behind one row, or null when the row can't be
 * expressed as simple filters (links followed with via, or "any of" conditions).
 */
export function drillDown(
  ssd: SSD,
  ast: QueryAst,
  result: QueryResult,
  row: Record<string, unknown>,
  window?: { dateField?: Ref | null; period?: Period | null },
): { tableKey: string; filter: string } | null {
  const table = tableById(ssd, ast.table)
  if (!table) return null
  const fieldOf = (id: string) => table.fields.find((f) => f.id === id)
  const filters: Filter[] = []
  const add = (ref: Ref, op: string, value?: unknown) => {
    const field = fieldOf(ref.field)
    if (ref.via?.length || !field || !OPERATORS[field.type].includes(op)) return false
    filters.push(value === undefined ? { field: ref.field, op } : { field: ref.field, op, value })
    return true
  }
  const where = ast.where
  if (where?.any?.length) return null
  for (const c of where?.all ?? []) {
    if (!('op' in c) || !add(c, c.op, c.value)) return null
  }
  const dateField = window?.dateField
  const period = window?.period
  if (dateField && period?.start && !add(dateField, 'gte', period.start)) return null
  if (dateField && period?.end && !add(dateField, 'lt', dayAfter(period.end))) return null
  const dims = result.columns.filter((c) => c.role === 'dimension')
  for (const [i, column] of dims.entries()) {
    const group = ast.group_by?.[i]
    if (!group) return null
    const value = row[column.key]
    if (value === null || value === undefined) {
      if (!add(group, 'is_empty')) return null
    } else if (column.type === 'reference') {
      if (!add(group, 'eq', (value as { id: string }).id)) return null
    } else if (column.type === 'period' && column.bucket) {
      if (!add(group, 'gte', value) || !add(group, 'lt', nextBucket(String(value), column.bucket))) return null
    } else if (!add(group, 'eq', value)) return null
  }
  return { tableKey: table.key, filter: JSON.stringify({ all: filters }) }
}
