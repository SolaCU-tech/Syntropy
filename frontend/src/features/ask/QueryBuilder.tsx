import { Plus, X } from 'lucide-react'
import { useState } from 'react'

import { PERIOD_LABELS } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Label, Select } from '@/components/ui/field'
import { FilterEditor } from '@/features/tables/FilterBuilder'
import { tableById, type SSD } from '@/lib/ssd'
import { isNumeric } from '@/lib/format'

import { chips, fieldChoices, refKey, type Ast, type Condition, type Measure } from './query'

const AGGS: { value: string; label: string; numeric: boolean }[] = [
  { value: 'sum', label: 'Total', numeric: true },
  { value: 'avg', label: 'Average', numeric: true },
  { value: 'max', label: 'Largest', numeric: true },
  { value: 'min', label: 'Smallest', numeric: true },
  { value: 'count_distinct', label: 'Number of different', numeric: false },
]
const BUCKETS = ['day', 'week', 'month', 'quarter', 'year']

/**
 * The visual query builder (spec section 19): table, then what to count or add up, what to
 * break it down by, filters and a date range. It edits the same query AST Ask produces.
 */
export function QueryBuilder({
  ssd,
  tables = ssd.tables,
  value,
  onChange,
}: {
  ssd: SSD
  /** The tables the member may ask about (spec section 5). */
  tables?: SSD['tables']
  value: Ast
  onChange: (ast: Ast) => void
}) {
  const base = tableById(ssd, value.table) ?? tables[0]
  const choices = fieldChoices(ssd, base)
  const numeric = choices.filter((c) => isNumeric(c.field))
  const dates = base.fields.filter((f) => f.type === 'date' || f.type === 'datetime')
  const conditions = (value.where?.all ?? []).filter((c): c is Condition => 'op' in c)
  const period = conditions.find((c) => c.op === 'in_period' && !c.via?.length)
  const others = conditions.filter((c) => c !== period)
  const [adding, setAdding] = useState(false)
  const periodKey = period ? `w${(value.where?.all ?? []).indexOf(period)}` : null
  const filterChips = chips(ssd, value).filter((c) => c.kind === 'filter' && c.key !== periodKey)

  const set = (patch: Partial<Ast>) => onChange({ ...value, ...patch })
  // Related-record conditions (ADR-33) come from Ask; the builder keeps them as they are.
  const kept = (value.where?.all ?? []).filter((c) => !('op' in c))
  const setConditions = (next: Condition[]) => {
    const ast = { ...value }
    if (next.length || kept.length) ast.where = { all: [...next, ...kept] }
    else delete ast.where
    onChange(ast)
  }
  const measures = value.measures ?? []
  const group = value.group_by?.[0]

  function setMeasure(i: number, m: Measure) {
    set({ measures: measures.map((x, j) => (j === i ? m : x)) })
  }

  return (
    <div className="flex flex-col gap-4 rounded-lg border bg-surface p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <Label htmlFor="qb-table">Table</Label>
          <Select
            id="qb-table"
            value={base.id}
            onChange={(e) => onChange({ table: e.target.value, measures: [{ agg: 'count' }] })}
          >
            {tables.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </Select>
        </div>
        {dates.length > 0 && (
          <div className="flex flex-col gap-1">
            <Label htmlFor="qb-period">Date range</Label>
            <Select
              id="qb-period"
              value={period ? String(period.value) : ''}
              onChange={(e) =>
                setConditions([
                  ...others,
                  ...(e.target.value ? [{ field: period?.field ?? dates[0].id, op: 'in_period', value: e.target.value }] : []),
                ])
              }
            >
              <option value="">All time</option>
              {Object.entries(PERIOD_LABELS)
                .filter(([k]) => k !== 'all')
                .map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
            </Select>
          </div>
        )}
      </div>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-sm font-medium text-ink">Show</legend>
        {measures.map((m, i) => (
          <div key={i} className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Calculation"
              value={m.agg === 'count' && !m.field ? 'count' : m.agg}
              onChange={(e) => {
                const agg = e.target.value
                if (agg === 'count') return setMeasure(i, { agg: 'count' })
                const pool = AGGS.find((a) => a.value === agg)?.numeric ? numeric : choices
                const keep = m.field && pool.some((c) => c.ref.field === m.field)
                setMeasure(i, keep ? { ...m, agg } : { agg, ...pool[0]?.ref })
              }}
            >
              <option value="count">Number of {base.label.toLowerCase()}</option>
              {AGGS.filter((a) => (a.numeric ? numeric.length : true)).map((a) => (
                <option key={a.value} value={a.value}>
                  {a.label}
                </option>
              ))}
            </Select>
            {m.field && (
              <Select
                aria-label="Of"
                value={refKey({ field: m.field, via: m.via })}
                onChange={(e) => {
                  const c = choices.find((x) => x.key === e.target.value)
                  if (c) setMeasure(i, { agg: m.agg, ...c.ref })
                }}
              >
                {(AGGS.find((a) => a.value === m.agg)?.numeric ? numeric : choices).map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </Select>
            )}
            {measures.length > 1 && (
              <Button variant="ghost" size="icon" aria-label="Remove" onClick={() => set({ measures: measures.filter((_, j) => j !== i), order_by: [] })}>
                <X />
              </Button>
            )}
          </div>
        ))}
        {measures.length < 3 && (
          <Button variant="outline" size="sm" className="self-start" onClick={() => set({ measures: [...measures, numeric[0] ? { agg: 'sum', ...numeric[0].ref } : { agg: 'count' }] })}>
            <Plus /> Add a number
          </Button>
        )}
      </fieldset>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <Label htmlFor="qb-group">Break down by</Label>
          <Select
            id="qb-group"
            value={group ? refKey(group) : ''}
            onChange={(e) => {
              const c = choices.find((x) => x.key === e.target.value)
              const dated = c && (c.field.type === 'date' || c.field.type === 'datetime')
              set({ group_by: c ? [{ ...c.ref, ...(dated ? { bucket: 'month' } : {}) }] : [], order_by: [] })
            }}
          >
            <option value="">Nothing (one total)</option>
            {choices
              .filter((c) => c.field.type !== 'decimal' && c.field.type !== 'integer')
              .map((c) => (
                <option key={c.key} value={c.key}>
                  {c.label}
                </option>
              ))}
          </Select>
        </div>
        {group && dates.some((d) => d.id === group.field) && !group.via?.length && (
          <div className="flex flex-col gap-1">
            <Label htmlFor="qb-bucket">Period</Label>
            <Select id="qb-bucket" value={group.bucket ?? 'month'} onChange={(e) => set({ group_by: [{ ...group, bucket: e.target.value }] })}>
              {BUCKETS.map((b) => (
                <option key={b} value={b}>
                  By {b}
                </option>
              ))}
            </Select>
          </div>
        )}
        {group && !dates.some((d) => d.id === group.field) && (
          <div className="flex flex-col gap-1">
            <Label htmlFor="qb-sort">Order</Label>
            <Select
              id="qb-sort"
              value={value.order_by?.[0] ? `${value.order_by[0].dir}:${value.limit ?? ''}` : ''}
              onChange={(e) => {
                const [dir, limit] = e.target.value.split(':')
                set(dir ? { order_by: [{ by: 'm0', dir: dir as 'asc' | 'desc' }], limit: limit ? Number(limit) : undefined } : { order_by: [], limit: undefined })
              }}
            >
              <option value="">Any order</option>
              <option value="desc:">Highest first</option>
              <option value="desc:10">Top 10</option>
              <option value="desc:5">Top 5</option>
              <option value="asc:">Lowest first</option>
            </Select>
          </div>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium text-ink">Filters</p>
        <div className="flex flex-wrap items-center gap-2">
          {filterChips.map((c) => (
              <span key={c.key} className="inline-flex items-center gap-1 rounded-full border border-ai/30 bg-ai-soft px-3 py-1 text-sm text-ink">
                {c.label}
                {c.remove && (
                  <button type="button" aria-label={`Remove ${c.label}`} onClick={() => onChange(c.remove!())}>
                    <X className="size-3.5" />
                  </button>
                )}
              </span>
            ))}
          {adding ? (
            <FilterEditor
              ssd={ssd}
              table={base}
              onCancel={() => setAdding(false)}
              onAdd={(f) => {
                setConditions([...conditions, f])
                setAdding(false)
              }}
            />
          ) : (
            <Button variant="outline" size="sm" onClick={() => setAdding(true)}>
              <Plus /> Add filter
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
