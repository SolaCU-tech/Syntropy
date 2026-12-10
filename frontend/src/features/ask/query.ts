/**
 * The query AST in owner language (spec sections 10 and 19): the interpretation strip's
 * chips, and the field choices the query builder offers.
 */
import { PERIOD_LABELS } from '@/api/reports'
import { formatValue } from '@/lib/format'
import { relationshipFor, tableById, type FieldDef, type SSD, type Table } from '@/lib/ssd'

export type Ref = { field: string; via?: string[] }
export type Condition = Ref & { op: string; value?: unknown }
export type Measure = { agg: string; field?: string | null; via?: string[] }
export type Group = Ref & { bucket?: string | null }
export type Sort = { by: string; dir: 'asc' | 'desc' }
export type Ast = {
  table: string
  where?: { all?: Condition[]; any?: Condition[] }
  select?: Ref[]
  group_by?: Group[]
  measures?: Measure[]
  order_by?: Sort[]
  limit?: number
}

export type Chip = { key: string; kind: 'table' | 'measure' | 'filter' | 'group' | 'sort'; label: string; remove?: () => Ast }

const AGG: Record<string, string> = {
  sum: 'Total',
  avg: 'Average',
  min: 'Smallest',
  max: 'Largest',
  count_distinct: 'Number of different',
}
const OPS: Record<string, string> = {
  eq: 'is',
  neq: 'is not',
  gt: 'more than',
  gte: 'from',
  lt: 'before',
  lte: 'at most',
  in: 'is any of',
  not_in: 'is none of',
  contains: 'contains',
  starts_with: 'starts with',
  is_empty: 'is empty',
  not_empty: 'is not empty',
}
const NUMBER_OPS: Record<string, string> = { gte: 'at least', lt: 'less than' }

/** The field a reference points at, following its links from the base table. */
export function resolve(ssd: SSD, base: Table, ref: Ref): { field: FieldDef; label: string } | null {
  let table: Table | undefined = base
  const prefix: string[] = []
  for (const step of ref.via ?? []) {
    const link: FieldDef | undefined = table?.fields.find((f) => f.id === step)
    const rel = link ? relationshipFor(ssd, link.id) : undefined
    if (!link || !rel) return null
    prefix.push(link.label)
    table = tableById(ssd, rel.to_table)
  }
  const field = table?.fields.find((f) => f.id === ref.field)
  if (!field) return null
  // "Customer" then "Area" reads as "Customer area"; a title field reads as the link itself.
  const label = prefix.length
    ? field.display_role === 'title'
      ? prefix.join(' ')
      : `${prefix.join(' ')} ${field.label.toLowerCase()}`
    : field.label
  return { field, label }
}

function measureLabel(ssd: SSD, base: Table, m: Measure): string {
  if (m.agg === 'count' && !m.field) return `Number of ${base.label.toLowerCase()}`
  const r = m.field ? resolve(ssd, base, { field: m.field, via: m.via }) : null
  const name = r?.label.toLowerCase() ?? 'value'
  if (m.agg === 'sum' && name.startsWith('total')) return r!.label
  return m.agg === 'count' ? `Number of ${name}` : `${AGG[m.agg] ?? m.agg} ${name}`
}

function conditionLabel(ssd: SSD, base: Table, c: Condition): string {
  const r = resolve(ssd, base, c)
  if (!r) return 'Unknown filter'
  if (c.op === 'in_period') return `${r.label}: ${(PERIOD_LABELS[c.value as keyof typeof PERIOD_LABELS] ?? String(c.value)).toLowerCase()}`
  const numeric = r.field.type === 'integer' || r.field.type === 'decimal'
  const op = (numeric && NUMBER_OPS[c.op]) || OPS[c.op] || c.op
  if (c.op === 'is_empty' || c.op === 'not_empty') return `${r.label} ${op}`
  const show = (v: unknown) => (r.field.type === 'reference' ? 'a chosen record' : formatValue(r.field, v) || String(v))
  const value = Array.isArray(c.value) ? c.value.map(show).join(', ') : show(c.value)
  return `${r.label} ${op} ${value}`
}

/** The interpretation strip: what was computed, as chips the owner can remove or edit. */
export function chips(ssd: SSD, ast: Ast): Chip[] {
  const base = tableById(ssd, ast.table)
  if (!base) return []
  const out: Chip[] = [{ key: 'table', kind: 'table', label: base.label }]
  for (const [i, m] of (ast.measures ?? []).entries()) {
    out.push({
      key: `m${i}`,
      kind: 'measure',
      label: measureLabel(ssd, base, m),
      remove: (ast.measures ?? []).length > 1 ? () => withoutMeasure(ast, i) : undefined,
    })
  }
  const match = ast.where?.any ? 'any' : 'all'
  const conditions = ast.where?.[match] ?? []
  for (const [i, c] of conditions.entries()) {
    if (!('op' in c)) continue
    out.push({
      key: `w${i}`,
      kind: 'filter',
      label: (match === 'any' && i > 0 ? 'or ' : '') + conditionLabel(ssd, base, c),
      remove: () => withWhere(ast, match, conditions.filter((_, j) => j !== i)),
    })
  }
  for (const [i, g] of (ast.group_by ?? []).entries()) {
    const r = resolve(ssd, base, g)
    out.push({
      key: `g${i}`,
      kind: 'group',
      label: `By ${(r?.label ?? 'field').toLowerCase()}${g.bucket ? ` (${g.bucket})` : ''}`,
      remove: () => withoutGroup(ast, i),
    })
  }
  for (const s of ast.select ?? []) {
    const r = resolve(ssd, base, s)
    if (r) out.push({ key: `s${s.field}`, kind: 'group', label: `Show ${r.label.toLowerCase()}` })
  }
  const sort = ast.order_by?.[0]
  if (sort && ast.limit) {
    out.push({ key: 'sort', kind: 'sort', label: `${sort.dir === 'desc' ? 'Top' : 'Bottom'} ${ast.limit}`, remove: () => ({ ...ast, order_by: [], limit: undefined }) })
  } else if (sort) {
    out.push({ key: 'sort', kind: 'sort', label: sort.dir === 'desc' ? 'Highest first' : 'Lowest first' })
  }
  return out
}

function withWhere(ast: Ast, match: 'all' | 'any', conditions: Condition[]): Ast {
  const next = { ...ast }
  if (conditions.length) next.where = { [match]: conditions }
  else delete next.where
  return next
}

function renumber(sorts: Sort[] | undefined, prefix: 'g' | 'm', removed: number): Sort[] {
  return (sorts ?? []).flatMap((s) => {
    if (!s.by.startsWith(prefix)) return [s]
    const n = Number(s.by.slice(1))
    if (n === removed) return []
    return [{ ...s, by: `${prefix}${n > removed ? n - 1 : n}` }]
  })
}

function withoutMeasure(ast: Ast, i: number): Ast {
  return { ...ast, measures: (ast.measures ?? []).filter((_, j) => j !== i), order_by: renumber(ast.order_by, 'm', i) }
}

function withoutGroup(ast: Ast, i: number): Ast {
  return { ...ast, group_by: (ast.group_by ?? []).filter((_, j) => j !== i), order_by: renumber(ast.order_by, 'g', i) }
}

/** A field the builder offers: on the base table or one link away. */
export type FieldChoice = { key: string; ref: Ref; field: FieldDef; label: string }

export function fieldChoices(ssd: SSD, base: Table): FieldChoice[] {
  const out: FieldChoice[] = base.fields.map((f) => ({ key: f.id, ref: { field: f.id }, field: f, label: f.label }))
  for (const link of base.fields.filter((f) => f.type === 'reference')) {
    const rel = relationshipFor(ssd, link.id)
    const target = rel ? tableById(ssd, rel.to_table) : undefined
    for (const f of target?.fields ?? []) {
      if (f.type === 'reference') continue
      const ref = { field: f.id, via: [link.id] }
      const r = resolve(ssd, base, ref)
      if (r && f.display_role !== 'title') out.push({ key: `${link.id}>${f.id}`, ref, field: f, label: r.label })
    }
  }
  return out
}

export function refKey(ref: Ref): string {
  return ref.via?.length ? `${ref.via.join('>')}>${ref.field}` : ref.field
}
