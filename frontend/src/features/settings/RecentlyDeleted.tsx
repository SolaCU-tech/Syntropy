import { RotateCcw } from 'lucide-react'
import { useNavigate } from 'react-router'

import { useDeletedWorkspaces, useRestoreWorkspace } from '@/api/team'
import { Button } from '@/components/ui/button'
import { useToast } from '@/components/toast-context'
import { cn } from '@/lib/utils'

function day(value: string): string {
  return new Date(value).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

/**
 * Businesses you deleted that can still be restored (docs/data-governance.md). Shows nothing
 * when there are none.
 */
export function RecentlyDeleted({ className, onRestored }: { className?: string; onRestored?: () => void }) {
  const deleted = useDeletedWorkspaces()
  const restore = useRestoreWorkspace()
  const navigate = useNavigate()
  const toast = useToast()
  const items = deleted.data ?? []
  if (items.length === 0) return null
  return (
    <section aria-label="Recently deleted" className={cn('flex flex-col gap-1', className)}>
      <p className="px-2 text-xs font-medium text-text-muted">Recently deleted</p>
      {items.map((w) => (
        <div key={w.id} className="flex items-center gap-2 px-2 py-1">
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm text-text-secondary">{w.name}</p>
            <p className="text-xs text-text-muted">Removed for good on {day(w.purge_after)}</p>
          </div>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={restore.isPending}
            onClick={() =>
              restore.mutate(w.id, {
                onSuccess: (workspace) => {
                  toast(`${workspace.name} restored`)
                  onRestored?.()
                  void navigate(`/w/${workspace.slug}/home`)
                },
              })
            }
          >
            <RotateCcw aria-hidden="true" /> Restore
          </Button>
        </div>
      ))}
    </section>
  )
}
