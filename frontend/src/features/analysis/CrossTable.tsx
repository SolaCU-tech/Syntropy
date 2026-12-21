import { useState } from 'react'

import type { QueryResult } from '@/api/reports'
import { Card, Select } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'

import { formatCell } from './result'

const MAX_COLUMNS = 12

type Margins = { rows: QueryResult; columns: QueryResult } | null | undefined

function key(value: unknown): string {
  if (value && typeof value === 'object' && 'id' in value) return String((value as { id: unknown }).id ?? '')
  return value === null || value === undefined ? '' : String(value)
}

/** A cross-table (Phase 7): the first grouping down, the second across, one measure in the
 * cells. Row and column totals come from the database (``margins``), so averages and
 * worked-out measures are right there too; without them (a preview) only cells show. */
export function CrossTable({ result, margins, totals }: { result: QueryResult; margins?: Margins; totals?: QueryResult | null }) {
  const { ssd } = useWorkspace()
  const dims = result.columns.filter((c) => c.role === 'dimension')
  const measures = result.columns.filter((c) => c.role === 'measure')
  const [chosen, setChosen] = useState(measures[0]?.key ?? '')
  const measure = measures.find((m) => m.key === chosen) ?? measures[0]
  if (dims.length !== 2 || !measure) {
    return <p className="text-sm text-text-secondary">A cross-table needs exactly two groupings and something to count or add up.</p>
  }
  const [down, across] = dims
  const rows = new Map<string, unknown>()
  const cols = new Map<string, unknown>()
  const cells = new Map<string, unknown>()
  for (const r of margins?.rows.rows ?? []) rows.set(key(r.g0), r.g0)
  for (const r of margins?.columns.rows ?? []) cols.set(key(r.g0), r.g0)
  for (const r of result.rows) {
    if (!rows.has(key(r.g0))) rows.set(key(r.g0), r.g0)
    if (!cols.has(key(r.g1))) cols.set(key(r.g1), r.g1)
    cells.set(`${key(r.g0)}|${key(r.g1)}`, r[measure.key])
  }
  const colKeys = [...cols.keys()].slice(0, MAX_COLUMNS)
  const rowTotal = new Map((margins?.rows.rows ?? []).map((r) => [key(r.g0), r[measure.key]]))
  const colTotal = new Map((margins?.columns.rows ?? []).map((r) => [key(r.g0), r[measure.key]]))
  const grand = totals?.rows[0]?.[measure.key]
  const show = (value: unknown) => (value === undefined ? '' : formatCell(measure, value, ssd ?? undefined))

  return (
    <Card className="overflow-x-auto p-0">
      {measures.length > 1 && (
        <div className="flex items-center gap-2 border-b p-3 text-sm">
          <label htmlFor="cross-measure" className="font-medium">
            Show
          </label>
          <Select id="cross-measure" className="h-8 w-auto" value={measure.key} onChange={(e) => setChosen(e.target.value)}>
            {measures.map((m) => (
              <option key={m.key} value={m.key}>
                {m.label}
              </option>
            ))}
          </Select>
        </div>
      )}
      <table className="w-full text-sm">
        <caption className="sr-only">
          {measure.label} by {down.label} and {across.label}
        </caption>
        <thead>
          <tr className="border-b bg-surface-muted">
            <th scope="col" className="p-2 text-left font-medium">
              {down.label} \ {across.label}
            </th>
            {colKeys.map((k) => (
              <th key={k} scope="col" className="p-2 text-right font-medium">
                {formatCell(across, cols.get(k), ssd ?? undefined)}
              </th>
            ))}
            {margins && (
              <th scope="col" className="p-2 text-right font-semibold">
                Total
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {[...rows.keys()].map((rk) => (
            <tr key={rk} className="border-b last:border-0">
              <th scope="row" className="p-2 text-left font-medium">
                {formatCell(down, rows.get(rk), ssd ?? undefined)}
              </th>
              {colKeys.map((ck) => (
                <td key={ck} className="p-2 text-right tabular">
                  {show(cells.get(`${rk}|${ck}`))}
                </td>
              ))}
              {margins && <td className="p-2 text-right font-semibold tabular">{show(rowTotal.get(rk))}</td>}
            </tr>
          ))}
        </tbody>
        {margins && (
          <tfoot>
            <tr className="border-t-2 font-semibold">
              <th scope="row" className="p-2 text-left">
                Total
              </th>
              {colKeys.map((ck) => (
                <td key={ck} className="p-2 text-right tabular">
                  {show(colTotal.get(ck))}
                </td>
              ))}
              <td className="p-2 text-right tabular">{show(grand)}</td>
            </tr>
          </tfoot>
        )}
      </table>
      {cols.size > MAX_COLUMNS && (
        <p className="border-t p-2 text-xs text-text-secondary">
          Showing the first {MAX_COLUMNS} of {cols.size} columns. Export to CSV to see them all.
        </p>
      )}
    </Card>
  )
}
