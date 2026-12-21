import type { Calc, CalcTerm } from '@/features/ask/query'

/** Worked-out measures that still fit the measures there are. */
export function validCalcs(calcs: Calc[] | undefined, count: number): Calc[] {
  const fits = (t: CalcTerm): boolean => ('measure' in t ? t.measure < count : 'number' in t ? true : fits(t.left) && fits(t.right))
  return (calcs ?? []).filter((c) => c.label.trim() && fits(c.expr.left) && fits(c.expr.right))
}
