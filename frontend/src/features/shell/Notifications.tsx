import { Bell } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'

import { useMarkNotificationsRead, useNotifications } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { useSyncState } from '@/features/sync/state'
import { formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

/** In-app notifications, such as "Your workspace is ready for review" (spec section 17). */
export function Notifications() {
  const online = useSyncState((s) => s.online)
  const notifications = useNotifications(online)
  const markRead = useMarkNotificationsRead()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const list = notifications.data ?? []
  const unread = list.filter((n) => !n.read_at).length

  const toggle = () => {
    setOpen(!open)
    if (!open && unread > 0) markRead.mutate()
  }

  return (
    <div className="relative">
      <Button variant="ghost" size="icon" aria-label={unread ? `Notifications, ${unread} new` : 'Notifications'} aria-expanded={open} onClick={toggle}>
        <Bell />
        {unread > 0 && <span className="absolute top-1.5 right-1.5 size-2 rounded-full bg-ai" aria-hidden="true" />}
      </Button>
      {open && (
        <>
          <button className="fixed inset-0 z-40 cursor-default" aria-label="Close notifications" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-50 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-lg border bg-surface p-2 shadow-lg">
            {list.length === 0 ? (
              <p className="p-3 text-sm text-text-secondary">Nothing new.</p>
            ) : (
              <ul className="flex max-h-96 flex-col overflow-y-auto">
                {list.map((n) => (
                  <li key={n.id}>
                    <button
                      className={cn('w-full rounded-md p-3 text-left hover:bg-secondary', !n.read_at && 'bg-ai-soft')}
                      onClick={() => {
                        setOpen(false)
                        if (n.link) navigate(n.link)
                      }}
                    >
                      <p className="font-medium">{n.title}</p>
                      {n.body && <p className="text-sm text-text-secondary">{n.body}</p>}
                      <p className="mt-1 text-xs text-text-muted">{formatDateTime(n.created_at)}</p>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  )
}
