import { ArrowDownRight, ArrowUpRight, ChevronRight, Info } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link } from 'react-router'

import type { Period, QueryColumn, QueryResult } from '@/api/reports'
import { Card } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { cn } from '@/lib/utils'

import { chartFor, drillDown, emptyGroups, formatAxis, formatCell, percentChange, toNumber, type QueryAst, type Ref } from './result'

/** The KPI row: each measure over the whole period, with the change from the previous one. */
export function Kpis({ totals, previous }: { totals: QueryResult; previous?: QueryResult | null }) {
  const { ssd } = useWorkspace()
  const row = totals.rows[0] ?? {}
  const before = previous?.rows[0]
  const measures = totals.columns.filter((c) => c.role === 'measure')
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      {measures.map((column) => {
        const change = before ? percentChange(row[column.key], before[column.key]) : null
        return (
          <Card key={column.key} className="p-4">
            <p className="text-sm text-text-secondary">{column.label}</p>
            <p className="mt-1 text-2xl font-semibold tabular">{formatCell(column, row[column.key], ssd ?? undefined)}</p>
            {before && (
              <p className="mt-1 text-sm text-text-secondary">
                {change === null ? (
                  'Nothing to compare with'
                ) : (
                  <span className="inline-flex items-center gap-1">
                    {change >= 0 ? <ArrowUpRight className="size-4" aria-hidden /> : <ArrowDownRight className="size-4" aria-hidden />}
                    <span className="font-medium text-ink tabular">
                      {change >= 0 ? 'Up' : 'Down'} {Math.abs(change).toFixed(change !== 0 && Math.abs(change) < 1 ? 1 : 0)}%
                    </span>{' '}
                    on the previous period ({formatCell(column, before[column.key], ssd ?? undefined)})
                  </span>
                )}
              </p>
            )}
          </Card>
        )
      })}
    </div>
  )
}

type ChartRow = { label: string; value: number; display: string }

function ChartTooltip({ active, payload }: { active?: boolean; payload?: { payload: ChartRow }[] }) {
  if (!active || !payload?.length) return null
  const row = payload[0].payload
  return (
    <div className="rounded-md border bg-surface px-3 py-2 text-sm shadow-md">
      <p className="text-text-secondary">{row.label}</p>
      <p className="font-semibold text-ink tabular">{row.display}</p>
    </div>
  )
}

const AXIS = { fontSize: 12, fill: 'var(--syn-text-secondary)' }

/** A line over date buckets or horizontal bars for categories; one measure, one colour. */
/** ``fill``: take the height of the box it sits in (a dashboard tile) instead of a fixed one. */
export function ResultChart({ result, kind, fill = false }: { result: QueryResult; kind: 'line' | 'bar'; fill?: boolean }) {
  const { ssd } = useWorkspace()
  const dim = result.columns.find((c) => c.role === 'dimension')
  const measure = result.columns.find((c) => c.role === 'measure')
  if (!dim || !measure) return null
  let data: ChartRow[] = result.rows.map((row) => ({
    label: formatCell(dim, row[dim.key], ssd ?? undefined),
    value: toNumber(row[measure.key]),
    display: formatCell(measure, row[measure.key], ssd ?? undefined),
  }))
  if (kind === 'line') {
    // Oldest first, whatever order the report sorts its table in.
    const order = result.rows.map((row, i) => [String(row[dim.key] ?? ''), i] as const).sort((a, b) => a[0].localeCompare(b[0]))
    data = order.map(([, i]) => data[i])
    return (
      <figure aria-label={`${measure.label} by ${dim.label}`} className={fill ? 'h-full min-h-32 w-full' : 'h-72 w-full'}>
        <ResponsiveContainer>
          <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--syn-border)" />
            <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: 'var(--syn-border)' }} minTickGap={16} />
            <YAxis tick={AXIS} tickLine={false} axisLine={false} width={64} tickFormatter={(v: number) => formatAxis(measure, v)} />
            <Tooltip content={<ChartTooltip />} cursor={{ stroke: 'var(--syn-text-secondary)', strokeDasharray: '3 3' }} />
            <Line
              type="monotone"
              dataKey="value"
              stroke="var(--syn-chart-1)"
              strokeWidth={2}
              dot={data.length <= 24 ? { r: 4, fill: 'var(--syn-chart-1)', stroke: 'var(--syn-surface)', strokeWidth: 2 } : false}
              activeDot={{ r: 5 }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </figure>
    )
  }
  const bars = [...data].sort((a, b) => b.value - a.value).slice(0, 15)
  return (
    <figure aria-label={`${measure.label} by ${dim.label}`} className="w-full" style={{ height: Math.max(120, bars.length * 36 + 32) }}>
      <ResponsiveContainer>
        <BarChart data={bars} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 0 }} barCategoryGap={6}>
          <CartesianGrid horizontal={false} stroke="var(--syn-border)" />
          <XAxis type="number" tick={AXIS} tickLine={false} axisLine={false} tickFormatter={(v: number) => formatAxis(measure, v)} />
          <YAxis type="category" dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: 'var(--syn-border)' }} width={128} />
          <Tooltip content={<ChartTooltip />} cursor={{ fill: 'var(--syn-border)', opacity: 0.4 }} />
          <Bar dataKey="value" fill="var(--syn-chart-1)" radius={[0, 4, 4, 0]} maxBarSize={24} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </figure>
  )
}

function numeric(column: QueryColumn) {
  return column.role === 'measure' || ['money', 'count', 'integer', 'decimal'].includes(column.type)
}

/** The result as a table; each grouped row links to the records behind it. */
export function ResultTable({
  result,
  ast,
  dateField,
  period,
}: {
  result: QueryResult
  ast?: QueryAst
  dateField?: Ref | null
  period?: Period | null
}) {
  const { workspace, ssd } = useWorkspace()
  const base = `/w/${workspace.slug}`
  const grouped = result.columns.some((c) => c.role === 'dimension')
  const listTable = ast && ssd ? ssd.tables.find((t) => t.id === ast.table) : undefined
  return (
    <div className="overflow-x-auto rounded-lg border bg-surface">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b bg-canvas text-left text-text-secondary">
            {result.columns.map((c) => (
              <th key={c.key} scope="col" className={cn('px-3 py-2 font-medium', numeric(c) && 'text-right')}>
                {c.label}
              </th>
            ))}
            <th className="w-8" aria-hidden />
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, i) => {
            let to: string | null = null
            if (grouped && ast && ssd) {
              const drill = drillDown(ssd, ast, result, row, { dateField, period })
              if (drill) to = `${base}/tables/${drill.tableKey}?filter=${encodeURIComponent(drill.filter)}`
            } else if (!grouped && listTable && typeof row.id === 'string') {
              to = `${base}/tables/${listTable.key}/${row.id}`
            }
            return (
              <tr key={i} className="border-b last:border-0 hover:bg-canvas">
                {result.columns.map((c, j) => {
                  const text = formatCell(c, row[c.key], ssd ?? undefined)
                  return (
                    <td key={c.key} className={cn('px-3 py-2', numeric(c) && 'text-right tabular')}>
                      {j === 0 && to ? (
                        <Link to={to} className="font-medium text-primary hover:underline">
                          {text}
                        </Link>
                      ) : (
                        text
                      )}
                    </td>
                  )
                })}
                <td className="px-2 text-text-muted">{to && <ChevronRight className="size-4" aria-hidden />}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {result.truncated && <p className="border-t px-3 py-2 text-sm text-text-secondary">Showing the first {result.rows.length} rows.</p>}
    </div>
  )
}

/** Chart (when it suits the data) above the table. */
export function ResultView({
  result,
  chart = 'auto',
  ast,
  dateField,
  period,
}: {
  result: QueryResult
  chart?: string
  ast?: QueryAst
  dateField?: Ref | null
  period?: Period | null
}) {
  const kind = chartFor(result, chart)
  if (!result.rows.length) {
    return <p className="rounded-lg border border-dashed bg-surface px-4 py-8 text-center text-text-secondary">No records in this period.</p>
  }
  const empty = emptyGroups(result)
  return (
    <div className="flex flex-col gap-4">
      {empty.length > 0 && (
        <p role="note" className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm text-warning-text">
          <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            Every record falls under "(none)" because {empty.map((c) => `"${c.label}"`).join(' and ')} is empty in your records, so this can't
            be split that way. Fill that column in, or ask by another column.
          </span>
        </p>
      )}
      {(kind === 'line' || kind === 'bar') && (
        <Card className="p-4">
          <ResultChart result={result} kind={kind} />
        </Card>
      )}
      {kind !== 'number' && <ResultTable result={result} ast={ast} dateField={dateField} period={period} />}
    </div>
  )
}
