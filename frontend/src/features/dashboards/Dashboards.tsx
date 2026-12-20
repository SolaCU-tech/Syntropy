import { LayoutGrid, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { useCreateDashboard, useDashboards } from '@/api/dashboards'
import { Button } from '@/components/ui/button'
import { Card, Input } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { canSaveReports } from '@/lib/roles'

/** The custom dashboards, on the Reports page, and a way to start a new one. */
export function Dashboards() {
  const { workspace } = useWorkspace()
  const dashboards = useDashboards(workspace.id)
  const create = useCreateDashboard(workspace.id)
  const navigate = useNavigate()
  const [title, setTitle] = useState('')
  const [naming, setNaming] = useState(false)
  const base = `/w/${workspace.slug}`
  const editable = canSaveReports(workspace.role)
  const list = dashboards.data ?? []
  if (!editable && !list.length) return null

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim()) return
    create.mutate({ title: title.trim() }, { onSuccess: (made) => navigate(`${base}/dashboards/${made.id}`) })
  }

  return (
    <section aria-labelledby="dashboards-heading" className="mb-8">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 id="dashboards-heading" className="font-semibold">
          Dashboards
        </h2>
        {editable && !naming && (
          <Button variant="outline" size="sm" className="ml-auto" onClick={() => setNaming(true)}>
            <Plus /> New dashboard
          </Button>
        )}
      </div>
      {naming && (
        <form onSubmit={submit} className="mb-3 flex flex-wrap items-center gap-2">
          <Input aria-label="Dashboard name" placeholder="For example: Monday check-in" value={title} onChange={(e) => setTitle(e.target.value)} className="w-64" autoFocus />
          <Button type="submit" disabled={!title.trim() || create.isPending}>
            Create
          </Button>
          <Button type="button" variant="ghost" onClick={() => setNaming(false)}>
            Cancel
          </Button>
        </form>
      )}
      {list.length ? (
        <ul className="grid gap-3 sm:grid-cols-3">
          {list.map((d) => (
            <li key={d.id}>
              <Card className="flex h-full items-center gap-3 p-4">
                <LayoutGrid className="size-5 text-text-muted" aria-hidden />
                <Link to={`${base}/dashboards/${d.id}`} className="font-medium text-ink hover:text-primary hover:underline">
                  {d.title}
                </Link>
                <span className="ml-auto text-sm text-text-secondary">{d.tiles?.length ?? 0} reports</span>
              </Card>
            </li>
          ))}
        </ul>
      ) : (
        !naming && <p className="text-sm text-text-secondary">Put the reports you check together on one screen, with one date range.</p>
      )}
    </section>
  )
}
