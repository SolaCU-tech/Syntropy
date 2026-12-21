import { Plus, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, Input, Select } from '@/components/ui/field'
import type { Calc, CalcExpr, CalcTerm } from '@/features/ask/query'

const OPS: [CalcExpr['op'], string][] = [
  ['-', 'minus'],
  ['+', 'plus'],
  ['/', 'divided by'],
  ['*', 'times'],
]

function termValue(t: CalcTerm): string {
  if ('measure' in t) return `m${t.measure}`
  if ('number' in t) return 'n'
  return 'x'
}

/** Worked-out measures (Phase 7): one measure minus, plus, over or times another (or a
 * number). The database works them out, at every grouping and in the totals. */
export function CalcEditor({ calcs, measures, onChange }: { calcs: Calc[]; measures: string[]; onChange: (calcs: Calc[]) => void }) {
  if (measures.length === 0) return null
  const set = (i: number, calc: Calc) => onChange(calcs.map((c, j) => (j === i ? calc : c)))
  const side = (calc: Calc, i: number, which: 'left' | 'right') => {
    const term = calc.expr[which]
    const choose = (v: string) => {
      const next: CalcTerm = v === 'n' ? { number: '100' } : { measure: Number(v.slice(1)) }
      set(i, { ...calc, expr: { ...calc.expr, [which]: next } })
    }
    return (
      <span className="flex items-center gap-1">
        <Select aria-label={which === 'left' ? 'First value' : 'Second value'} className="h-8 w-auto" value={termValue(term)} onChange={(e) => choose(e.target.value)}>
          {measures.map((label, m) => (
            <option key={m} value={`m${m}`}>
              {label}
            </option>
          ))}
          <option value="n">A number</option>
        </Select>
        {'number' in term && (
          <Input
            aria-label="Number"
            inputMode="decimal"
            className="h-8 w-24"
            value={term.number}
            onChange={(e) => set(i, { ...calc, expr: { ...calc.expr, [which]: { number: e.target.value.trim() || '0' } } })}
          />
        )}
      </span>
    )
  }
  return (
    <Card className="flex flex-col gap-3 p-4">
      <div>
        <h3 className="font-medium">Worked-out measures</h3>
        <p className="text-sm text-text-secondary">For example profit (total sales minus total costs) or the share paid (amount paid divided by total).</p>
      </div>
      {calcs.map((calc, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2 text-sm">
          <Input aria-label="Name" className="h-8 w-40" value={calc.label} onChange={(e) => set(i, { ...calc, label: e.target.value })} />
          <span>=</span>
          {side(calc, i, 'left')}
          <Select aria-label="How" className="h-8 w-auto" value={calc.expr.op} onChange={(e) => set(i, { ...calc, expr: { ...calc.expr, op: e.target.value as CalcExpr['op'] } })}>
            {OPS.map(([op, label]) => (
              <option key={op} value={op}>
                {label}
              </option>
            ))}
          </Select>
          {side(calc, i, 'right')}
          <Select aria-label="Shown as" className="h-8 w-auto" value={calc.format ?? 'number'} onChange={(e) => set(i, { ...calc, format: e.target.value as Calc['format'] })}>
            <option value="number">a number</option>
            <option value="money">money</option>
            <option value="percent">a percent</option>
          </Select>
          <Button variant="ghost" size="icon" aria-label={`Remove ${calc.label || 'this measure'}`} onClick={() => onChange(calcs.filter((_, j) => j !== i))}>
            <Trash2 />
          </Button>
        </div>
      ))}
      {calcs.length < 4 && (
        <Button
          variant="outline"
          size="sm"
          className="self-start"
          onClick={() =>
            onChange([...calcs, { label: 'Worked out', format: 'number', expr: { op: measures.length > 1 ? '-' : '/', left: { measure: 0 }, right: measures.length > 1 ? { measure: 1 } : { number: '100' } } }])
          }
        >
          <Plus /> Add a worked-out measure
        </Button>
      )}
    </Card>
  )
}
