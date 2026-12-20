import { CircleAlert, CircleCheck, Sparkles } from 'lucide-react'
import { Link } from 'react-router'

import { useQuality, type QualityFinding, type QualityTable } from '@/api/changes'
import { Card, EmptyState } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'

function findingLink(base: string, table: QualityTable, finding: QualityFinding): string | null {
  const path = `${base}/tables/${table.key}`
  if (finding.needs_check) return `${path}?needs_check=true`
  if (finding.filter) return `${path}?filter=${encodeURIComponent(JSON.stringify(finding.filter))}`
  return null
}

/** The data-quality panel (FR-23): each table's problems, with a way to fix each. */
export function QualityPanel({ onShowSuggestion }: { onShowSuggestion: (id: string) => void }) {
  const { workspace } = useWorkspace()
  const quality = useQuality(workspace.id)
  const base = `/w/${workspace.slug}`

  if (quality.isPending) return <p className="text-text-secondary">Checking your data…</p>
  if (quality.error) return <EmptyState title="We couldn't check your data">{(quality.error as Error).message}</EmptyState>
  const tables = quality.data.tables
  const clean = tables.every((t) => t.findings.length === 0)
  if (clean) {
    return (
      <EmptyState icon={<CircleCheck />} title="Nothing to fix">
        No missing details, repeated records or odd values in any table.
      </EmptyState>
    )
  }
  return (
    <div className="flex flex-col gap-4">
      {tables.map((table) => (
        <Card key={table.id} className="p-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="font-medium text-ink">
              <Link to={`${base}/tables/${table.key}`} className="hover:underline">
                {table.label}
              </Link>
            </h2>
            <p className="text-xs text-text-muted">
              {table.records.toLocaleString('en-NG')} records
              {table.checked < table.records && ` (the first ${table.checked.toLocaleString('en-NG')} checked)`}
            </p>
          </div>
          {table.findings.length === 0 ? (
            <p className="mt-2 flex items-center gap-2 text-sm text-text-secondary">
              <CircleCheck className="size-4 text-success" aria-hidden="true" /> Nothing to fix.
            </p>
          ) : (
            <ul className="mt-2 flex flex-col gap-3">
              {table.findings.map((f, i) => {
                const link = findingLink(base, table, f)
                return (
                  <li key={i} className="flex flex-col gap-1.5 text-sm">
                    <p className="flex items-start gap-2 text-ink">
                      <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning-text" aria-hidden="true" />
                      {f.text}
                    </p>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pl-6">
                      {f.proposals.map((id) => (
                        <button
                          key={id}
                          type="button"
                          onClick={() => onShowSuggestion(id)}
                          className="inline-flex items-center gap-1 font-medium text-ai hover:underline"
                        >
                          <Sparkles className="size-3.5" aria-hidden="true" /> See the suggested fix
                        </button>
                      ))}
                      {link && (
                        <Link to={link} className="text-primary hover:underline">
                          Show these records
                        </Link>
                      )}
                      {!link &&
                        (f.records ?? []).map((r) => (
                          <Link key={r.id} to={`${base}/tables/${table.key}/${r.id}`} className="text-primary hover:underline">
                            {r.title}
                          </Link>
                        ))}
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>
      ))}
    </div>
  )
}
