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
/** Records of another table that belong to a base record (ADR-33): by a link, or by value. */
export type Related = { table: string; link?: string; on?: string; to?: string; where?: { all?: Condition[] } }
export type RelatedCondition = { related: Related; has: string; agg?: string; field?: string; value?: unknown }
export type RelatedColumn = { related: Related; agg?: string; field?: string }
/** A worked-out measure (Phase 7): arithmetic over the summary's measures. */
export type CalcTerm = { measure: number } | { number: string } | CalcExpr
export type CalcExpr = { op: '+' | '-' | '*' | '/'; left: CalcTerm; right: CalcTerm }
export type Calc = { label: string; expr: CalcExpr; format?: 'number' | 'money' | 'percent' }
export type Ast = {
  table: string
  calcs?: Calc[]
  where?: { all?: (Condition | RelatedCondition)[]; any?: (Condition | RelatedCondition)[] }
  select?: Ref[]
  related?: RelatedColumn[]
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

const COMPARE: Record<string, string> = { eq: 'exactly', gt: 'more than', gte: 'at least', lt: 'fewer than', lte: 'at most' }

function relatedNoun(ssd: SSD, r: Related): string {
  const table = tableById(ssd, r.table)
  const noun = (table?.label ?? 'records').toLowerCase()
  const narrowed = (r.where?.all ?? []).map((c) => (table ? conditionLabel(ssd, table, c).toLowerCase() : '')).filter(Boolean)
  return narrowed.length ? `${noun} where ${narrowed.join(' and ')}` : noun
}

function relatedAmount(ssd: SSD, item: { related: Related; agg?: string; field?: string }): string {
  const table = tableById(ssd, item.related.table)
  const field = table?.fields.find((f) => f.id === item.field)
  if (!field || !item.agg || item.agg === 'count') return 'number of'
  const name = field.label.toLowerCase()
  if (item.agg === 'sum' && name.startsWith('total')) return 'total'
  return `${(AGG[item.agg] ?? item.agg).toLowerCase()} ${name} of`
}

/** "No credit sales", "More than 3 orders", "Total amount of sales at least 50,000". */
export function relatedConditionLabel(ssd: SSD, c: RelatedCondition): string {
  const noun = relatedNoun(ssd, c.related)
  if (c.has === 'none') return `No ${noun}`
  if (c.has === 'any') return `Has ${noun}`
  const amount = relatedAmount(ssd, c)
  const value = typeof c.value === 'number' ? c.value.toLocaleString() : String(c.value ?? '')
  if (amount === 'number of') return `${COMPARE[c.has] ?? c.has} ${value} ${noun}`.replace(/^./, (x) => x.toUpperCase())
  return `${amount.replace(/^./, (x) => x.toUpperCase())} ${noun} ${COMPARE[c.has] ?? c.has} ${value}`
}

function relatedColumnLabel(ssd: SSD, c: RelatedColumn): string {
  return `Show ${relatedAmount(ssd, c)} ${relatedNoun(ssd, c.related)}`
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
    const label = 'related' in c ? relatedConditionLabel(ssd, c) : 'op' in c ? conditionLabel(ssd, base, c) : null
    if (!label) continue
    out.push({
      key: `w${i}`,
      kind: 'filter',
      label: (match === 'any' && i > 0 ? 'or ' : '') + label,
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
  for (const [i, r] of (ast.related ?? []).entries()) {
    out.push({ key: `r${i}`, kind: 'group', label: relatedColumnLabel(ssd, r), remove: () => withoutRelated(ast, i) })
  }
  const sort = ast.order_by?.[0]
  if (sort && ast.limit) {
    out.push({ key: 'sort', kind: 'sort', label: `${sort.dir === 'desc' ? 'Top' : 'Bottom'} ${ast.limit}`, remove: () => ({ ...ast, order_by: [], limit: undefined }) })
  } else if (sort) {
    out.push({ key: 'sort', kind: 'sort', label: sort.dir === 'desc' ? 'Highest first' : 'Lowest first' })
  }
  return out
}

function withWhere(ast: Ast, match: 'all' | 'any', conditions: (Condition | RelatedCondition)[]): Ast {
  const next = { ...ast }
  if (conditions.length) next.where = { [match]: conditions }
  else delete next.where
  return next
}

function renumber(sorts: Sort[] | undefined, prefix: 'g' | 'm' | 'r', removed: number): Sort[] {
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

function withoutRelated(ast: Ast, i: number): Ast {
  const related = (ast.related ?? []).filter((_, j) => j !== i)
  const next: Ast = { ...ast, related, order_by: renumber(ast.order_by, 'r', i) }
  if (!related.length) delete next.related
  return next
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
