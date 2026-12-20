import { BellOff, ChevronRight, Lightbulb, X } from 'lucide-react'
import { useId, useState } from 'react'
import { Link } from 'react-router'

import { linkPath, useHideInsight, type Insight, type InsightChart } from '@/api/insights'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'
import { formatMoney } from '@/lib/format'

function fullValue(chart: InsightChart, value: string) {
  return chart.type === 'money' ? formatMoney(value, chart.currency ?? 'NGN') : Number(value).toLocaleString('en-NG')
}

/**
 * A small picture of the finding: a sparkline for a trend, short bars for a comparison.
 * Plain SVG and HTML, so Home doesn't load a chart library. Teal marks analysis.
 */
export function MiniChart({ chart }: { chart: InsightChart }) {
  const values = chart.points.map((p) => Math.max(0, Number(p.value) || 0))
  const max = Math.max(...values, 0)
  if (!chart.points.length || max === 0) return null
  if (chart.kind === 'line') {
    const w = 120
    const h = 32
    const step = values.length > 1 ? w / (values.length - 1) : 0
    const points = values.map((v, i) => `${(i * step).toFixed(1)},${(h - 2 - (v / max) * (h - 4)).toFixed(1)}`).join(' ')
    const [lx, ly] = points.split(' ').at(-1)!.split(',')
    return (
      <svg viewBox={`-3 -3 ${w + 6} ${h + 6}`} className="h-9 w-32" role="img" aria-label="Trend over recent months">
        <polyline points={points} fill="none" stroke="var(--syn-ai)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={lx} cy={ly} r={3} fill="var(--syn-ai)" stroke="var(--syn-surface)" strokeWidth={1.5} />
      </svg>
    )
  }
  return (
    <ul className="flex w-full flex-col gap-1.5 text-xs" aria-label="Breakdown">
      {chart.points.map((p, i) => (
        <li key={i} className="grid grid-cols-[minmax(0,7rem)_1fr_auto] items-center gap-2">
          <span className="truncate text-text-secondary">{p.label}</span>
          <span className="h-2 rounded-r bg-ai" style={{ width: `${Math.max(2, (values[i] / max) * 100)}%` }} />
          <span className="tabular text-ink">{fullValue(chart, p.value)}</span>
        </li>
      ))}
    </ul>
  )
}

/** One insight: the sentence, the key number, a small chart, why it's here and the records behind it. */
export function InsightCard({ insight }: { insight: Insight }) {
  const { workspace } = useWorkspace()
  const hide = useHideInsight(workspace.id)
  const [why, setWhy] = useState(false)
  const whyId = useId()
  const base = `/w/${workspace.slug}`
  const headline = insight.numbers[insight.headline]
  const canChange = canSaveReports(workspace.role)
  return (
    <Card className="flex flex-col gap-3 border-l-4 border-l-ai p-4">
      <div className="flex items-start gap-2">
        <Lightbulb className="mt-0.5 size-4 shrink-0 text-ai" aria-hidden />
        <h3 className="text-sm font-medium text-text-secondary">{insight.title}</h3>
        {canChange && (
          <Button
            variant="ghost"
            size="icon"
            className="-mt-2 -mr-2 ml-auto size-8"
            aria-label={`Dismiss: ${insight.title}`}
            disabled={hide.isPending}
            onClick={() => hide.mutate({ id: insight.id })}
          >
            <X />
          </Button>
        )}
      </div>
      {headline && <p className="text-2xl font-semibold tabular text-ink">{headline.text}</p>}
      <p className="text-ink">{insight.sentence}</p>
      {insight.chart && <MiniChart chart={insight.chart} />}
      <div className="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        {insight.link && (
          <Link to={linkPath(base, insight.link)} className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
            See the records <ChevronRight className="size-4" aria-hidden />
          </Link>
        )}
        <button type="button" className="text-text-secondary underline-offset-2 hover:underline" aria-expanded={why} aria-controls={whyId} onClick={() => setWhy(!why)}>
          Why am I seeing this?
        </button>
        {canChange && (
          <label className="ml-auto inline-flex items-center gap-1 text-text-secondary">
            <BellOff className="size-4" aria-hidden />
            <span className="sr-only">Snooze</span>
            <select
              className="bg-transparent text-sm"
              value=""
              disabled={hide.isPending}
              onChange={(e) => e.target.value && hide.mutate({ id: insight.id, days: Number(e.target.value) as 1 | 7 | 30 })}
            >
              <option value="">Snooze</option>
              <option value="1">For a day</option>
              <option value="7">For a week</option>
              <option value="30">For a month</option>
            </select>
          </label>
        )}
      </div>
      {why && (
        <p id={whyId} className="rounded-md bg-ai-soft px-3 py-2 text-sm text-ink">
          {insight.why}
        </p>
      )}
    </Card>
  )
}
