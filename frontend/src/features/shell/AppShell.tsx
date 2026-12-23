import {
  Activity,
  FileText,
  Home,
  Inbox,
  LogOut,
  Menu,
  MessageCircleQuestion,
  Plus,
  Settings,
  Sparkles,
  Table2,
  ChartColumn,
  Upload,
  ChevronsUpDown,
  type LucideIcon,
} from 'lucide-react'
import { useState } from 'react'
import { Link, NavLink, Outlet, useNavigate } from 'react-router'

import { useProposals } from '@/api/changes'
import { useWorkspaces } from '@/api/hooks'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/features/auth/auth-context'
import { RecentlyDeleted } from '@/features/settings/RecentlyDeleted'
import { SyncPill } from '@/features/sync/SyncPill'
import { useWorkspace } from '@/features/workspace/context'
import { canManageMembers } from '@/lib/roles'
import { cn } from '@/lib/utils'

import { Notifications } from './Notifications'

type NavItem = { to: string; label: string; icon: LucideIcon; managers?: boolean }

// ADR-16: Home, Tables, Forms, Ask, Reports, Suggestions, Imports, Activity, Settings.
const groups: { title?: string; items: NavItem[] }[] = [
  { items: [{ to: 'home', label: 'Home', icon: Home }] },
  {
    title: 'Your data',
    items: [
      { to: 'tables', label: 'Tables', icon: Table2 },
      { to: 'forms', label: 'Forms', icon: FileText },
    ],
  },
  {
    title: 'Understand',
    items: [
      { to: 'ask', label: 'Ask', icon: MessageCircleQuestion },
      { to: 'reports', label: 'Reports', icon: ChartColumn },
    ],
  },
  { title: 'Improve', items: [{ to: 'suggestions', label: 'Suggestions', icon: Sparkles, managers: true }] },
]
const bottomItems: NavItem[] = [
  { to: 'imports', label: 'Imports', icon: Upload },
  { to: 'activity', label: 'Activity', icon: Activity },
  { to: 'settings', label: 'Settings', icon: Settings },
]

function SideLink({ item, base, onClick, badge }: { item: NavItem; base: string; onClick?: () => void; badge?: number }) {
  return (
    <NavLink
      to={`${base}/${item.to}`}
      onClick={onClick}
      className={({ isActive }) =>
        cn(
          'flex h-9 items-center gap-3 rounded-md px-3 text-sm text-on-brand/80 transition-colors hover:bg-white/10 hover:text-on-brand',
          isActive && 'bg-white/12 font-medium text-on-brand shadow-[inset_2px_0_0_var(--syn-gold)]',
        )
      }
    >
      <item.icon className="size-4" aria-hidden="true" />
      {item.label}
      {!!badge && (
        <span className="ml-auto rounded-full bg-gold px-1.5 text-xs font-medium text-brand tabular" aria-label={`${badge} waiting`}>
          {badge}
        </span>
      )}
    </NavLink>
  )
}

function Sidebar({ base, onNavigate }: { base: string; onNavigate?: () => void }) {
  const { workspace } = useWorkspace()
  const manager = canManageMembers(workspace.role)
  // Suggestions waiting for a decision: the nav badge (spec section 16).
  const waiting = useProposals(workspace.id, 'pending', manager && !!workspace.id).data?.length ?? 0
  return (
    <div className="flex h-full flex-col gap-4 bg-brand px-3 py-4 text-on-brand">
      <div className="px-3">
        <p className="text-lg font-semibold text-champagne-on-brand">Syntropy</p>
        <WorkspaceSwitcher current={workspace.slug} name={workspace.name} onNavigate={onNavigate} />
      </div>
      <nav aria-label="Main" className="flex flex-1 flex-col gap-4 overflow-y-auto">
        {groups
          .map((group) => ({ ...group, items: group.items.filter((item) => !item.managers || manager) }))
          .filter((group) => group.items.length > 0)
          .map((group, i) => (
            <div key={i} className="flex flex-col gap-0.5">
              {group.title && (
                <p className="px-3 pb-1 text-[11px] font-medium tracking-wide text-on-brand/55 uppercase">{group.title}</p>
              )}
              {group.items.map((item) => (
                <SideLink
                  key={item.to}
                  item={item}
                  base={base}
                  onClick={onNavigate}
                  badge={item.to === 'suggestions' ? waiting : undefined}
                />
              ))}
            </div>
          ))}
        <div className="mt-auto flex flex-col gap-0.5">
          {bottomItems.map((item) => (
            <SideLink key={item.to} item={item} base={base} onClick={onNavigate} />
          ))}
        </div>
      </nav>
    </div>
  )
}

/** "23 Dec, 21:40": tells businesses with one name apart. */
function started(value: string): string {
  return new Date(value).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

/** The business name opens a list of your businesses, plus "New business" (onboarding). */
export function WorkspaceSwitcher({ current, name, onNavigate }: { current: string; name: string; onNavigate?: () => void }) {
  const { user } = useAuth()
  const workspaces = useWorkspaces(user?.id)
  const [open, setOpen] = useState(false)
  const sameName = (n: string) => (workspaces.data ?? []).filter((w) => w.name.trim().toLowerCase() === n.trim().toLowerCase()).length > 1
  const close = () => {
    setOpen(false)
    onNavigate?.()
  }
  return (
    <div className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="true"
        onClick={() => setOpen((o) => !o)}
        className="-mx-1 flex w-full items-center gap-1 rounded px-1 py-0.5 text-left text-xs text-on-brand/70 hover:bg-white/10 hover:text-on-brand"
        title="Switch business"
      >
        <span className="truncate">{name}</span>
        <ChevronsUpDown className="size-3 shrink-0" aria-hidden="true" />
      </button>
      {open && (
        <div role="menu" aria-label="Your businesses" className="absolute top-full left-0 z-30 mt-1 w-56 rounded-md border bg-surface p-1 text-sm text-ink shadow-lg">
          {(workspaces.data ?? []).map((w) => (
            <Link
              key={w.slug}
              role="menuitem"
              to={`/w/${w.slug}/home`}
              onClick={close}
              aria-current={w.slug === current ? 'true' : undefined}
              className={cn('flex items-center justify-between gap-2 rounded px-2 py-1.5 hover:bg-accent', w.slug === current && 'font-medium')}
            >
              <span className="min-w-0">
                <span className="block truncate">{w.name}</span>
                {sameName(w.name) && <span className="block text-xs text-text-muted">Started {started(w.created_at)}</span>}
              </span>
              {w.status === 'setup' && <span className="shrink-0 text-xs text-text-muted">Setting up</span>}
            </Link>
          ))}
          <RecentlyDeleted className="mt-1 border-t pt-1" onRestored={close} />
          <Link role="menuitem" to="/start" onClick={close} className="mt-1 flex items-center gap-2 rounded border-t px-2 py-1.5 text-primary hover:bg-accent">
            <Plus className="size-4" aria-hidden="true" /> New business
          </Link>
        </div>
      )}
    </div>
  )
}

export function AppShell() {
  const { workspace, tables } = useWorkspace()
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const [menuOpen, setMenuOpen] = useState(false)
  const base = `/w/${workspace.slug}`
  const firstTable = tables[0]

  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-60 shrink-0 md:block">
        <Sidebar base={base} />
      </aside>

      {menuOpen && (
        <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <button className="absolute inset-0 bg-ink/40" aria-label="Close menu" onClick={() => setMenuOpen(false)} />
          <div className="absolute inset-y-0 left-0 w-64">
            <Sidebar base={base} onNavigate={() => setMenuOpen(false)} />
          </div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-surface/95 px-4 backdrop-blur">
          <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu" onClick={() => setMenuOpen(true)}>
            <Menu />
          </Button>
          <p className="truncate font-medium text-ink md:hidden">{workspace.name}</p>
          {firstTable && (
            <form
              role="search"
              className="ml-2 hidden max-w-sm flex-1 md:block"
              onSubmit={(e) => {
                e.preventDefault()
                const q = new FormData(e.currentTarget).get('q')?.toString().trim()
                if (q) navigate(`${base}/ask?q=${encodeURIComponent(q)}&go=1`)
                e.currentTarget.reset()
              }}
            >
              <input
                name="q"
                aria-label="Ask a question"
                placeholder="Ask a question…"
                maxLength={300}
                className="h-9 w-full rounded-md border bg-canvas px-3 text-sm outline-none focus:border-ai"
              />
            </form>
          )}
          <div className="ml-auto flex items-center gap-2">
            <SyncPill workspaceId={workspace.id} slug={workspace.slug} />
            <Notifications />
            {firstTable && (
              <Button size="sm" className="hidden sm:inline-flex" onClick={() => navigate(`${base}/forms`)}>
                <Plus /> New
              </Button>
            )}
            <span className="hidden text-sm text-text-secondary lg:inline">{user?.first_name || user?.username}</span>
            <Button variant="ghost" size="icon" aria-label="Sign out" title="Sign out" onClick={() => void logout()}>
              <LogOut />
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 pb-24 md:px-8 md:pb-10">
          <Outlet />
        </main>

        {/* Mobile: Home, Tables, a large +, Reports and More (spec section 15). */}
        <nav aria-label="Quick" className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t bg-surface md:hidden">
          <MobileTab to={`${base}/home`} icon={Home} label="Home" />
          <MobileTab to={`${base}/tables`} icon={Table2} label="Tables" />
          <NavLink
            to={`${base}/forms`}
            aria-label="New record"
            className="mx-auto -mt-5 flex size-14 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-md"
          >
            <Plus className="size-6" />
          </NavLink>
          <MobileTab to={`${base}/reports`} icon={ChartColumn} label="Reports" />
          <button className="flex flex-col items-center justify-center gap-0.5 py-2 text-xs text-text-secondary" onClick={() => setMenuOpen(true)}>
            <Inbox className="size-5" aria-hidden="true" />
            More
          </button>
        </nav>
      </div>
    </div>
  )
}

function MobileTab({ to, icon: Icon, label }: { to: string; icon: LucideIcon; label: string }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        cn('flex flex-col items-center justify-center gap-0.5 py-2 text-xs text-text-secondary', isActive && 'font-medium text-primary')
      }
    >
      <Icon className="size-5" aria-hidden="true" />
      {label}
    </NavLink>
  )
}
