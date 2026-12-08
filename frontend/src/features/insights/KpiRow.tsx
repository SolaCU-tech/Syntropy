import { ArrowDownRight, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router'

import { linkPath, type Kpi } from '@/api/insights'
import { Card } from '@/components/ui/field'

function Change({ kpi }: { kpi: Kpi }) {
  if (!kpi.previous || !kpi.compared_with) return null
  if (kpi.change === null) return <p className="mt-1 text-sm text-text-secondary">Nothing to compare with yet</p>
  const value = Number(kpi.change)
  const up = value >= 0
  return (
    <p className="mt-1 inline-flex items-center gap-1 text-sm text-text-secondary">
      {up ? <ArrowUpRight className="size-4" aria-hidden /> : <ArrowDownRight className="size-4" aria-hidden />}
      <span className="font-medium text-ink tabular">
        {up ? 'Up' : 'Down'} {Math.abs(value).toFixed(Math.abs(value) < 10 && value !== 0 ? 1 : 0)}%
      </span>
      <span>
        on {kpi.compared_with} ({kpi.previous.text})
      </span>
    </p>
  )
}

/** The KPI row on Home: numbers chosen from the structure, each opening its records. */
export function KpiRow({ kpis, base }: { kpis: Kpi[]; base: string }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {kpis.map((kpi) => {
        const body = (
          <Card className="h-full p-4 hover:shadow-md">
            <p className="text-sm text-text-secondary">{kpi.label}</p>
            <p className="mt-1 text-2xl font-semibold tabular text-ink">{kpi.value.text}</p>
            <Change kpi={kpi} />
          </Card>
        )
        return kpi.link ? (
          <Link key={kpi.key} to={linkPath(base, kpi.link)} aria-label={`${kpi.label}: ${kpi.value.text}. See the records`}>
            {body}
          </Link>
        ) : (
          <div key={kpi.key}>{body}</div>
        )
      })}
    </div>
  )
}
