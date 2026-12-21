import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'

import type { Workspace } from '@/api/client'
import type { AIUsage, AuditPage, Members } from '@/api/team'
import { ActivityPage } from '@/features/activity/ActivityPage'
import { TablesIndex } from '@/features/tables/TablesIndex'
import { WorkspaceContext } from '@/features/workspace/context'
import { visibleTables } from '@/lib/access'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { RecentlyDeleted } from './RecentlyDeleted'
import { SettingsPage } from './SettingsPage'

const base = `/api/workspaces/${workspace.id}`

const members: Members = {
  members: [
    { id: 1, user_id: 1, name: 'Ade', email: 'ade@example.com', role: 'owner', table_access: null, joined_at: '2026-12-01T10:00:00Z', is_you: true },
    { id: 2, user_id: 2, name: 'Bola', email: 'bola@example.com', role: 'editor', table_access: ['tbl_sales'], joined_at: '2026-12-02T10:00:00Z', is_you: false },
  ],
  invitations: [],
}

const usage: AIUsage = {
  month: '2026-12',
  this_month: [{ purpose: 'ask', label: 'Ask', calls: 12, cost_usd: '0.0400' }],
  month_cost_usd: '0.0400',
  total_cost_usd: '0.3600',
  budget_usd: '2.00',
  ask_today: 3,
  ask_per_day: 200,
  builds_today: 0,
  builds_per_day: 10,
}

type Route = (init?: RequestInit) => unknown

function mockApi(routes: Record<string, Route>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderWith(ui: React.ReactNode, ws: Partial<Workspace> = {}) {
  const current = { ...workspace, ...ws } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <WorkspaceContext.Provider
          value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: visibleTables(retailSSD, current.table_access) }}
        >
          {ui}
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Settings', () => {
  it('changes the workspace currency', async () => {
    const user = userEvent.setup()
    let sent: unknown
    mockApi({
      [`GET ${base}/members/`]: () => members,
      [`GET ${base}/ai-usage/`]: () => usage,
      [`PATCH ${base}/`]: (init) => {
        sent = JSON.parse(String(init?.body))
        return { ...workspace, currency: 'GHS' }
      },
    })
    renderWith(<SettingsPage />)
    await user.selectOptions(screen.getByLabelText('Currency'), 'GHS')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent).toEqual({ name: workspace.name, timezone: 'Africa/Lagos', currency: 'GHS' }))
  })

  it('lists members with their tables and invites an editor to some tables', async () => {
    const user = userEvent.setup()
    let sent: unknown
    mockApi({
      [`GET ${base}/members/`]: () => members,
      [`GET ${base}/ai-usage/`]: () => usage,
      [`POST ${base}/members/invite/`]: (init) => {
        sent = JSON.parse(String(init?.body))
        return members
      },
    })
    renderWith(<SettingsPage />)
    const list = await screen.findByRole('list', { name: 'Members' })
    expect(within(list).getByText('Bola')).toBeInTheDocument()
    expect(within(list).getByText('Sales')).toBeInTheDocument()
    expect(await screen.findByText('3')).toBeInTheDocument() // questions asked today

    await user.type(screen.getByLabelText('Invite by email'), 'chidi@example.com')
    await user.click(screen.getByLabelText('Only some tables'))
    await user.click(screen.getByLabelText('Sales'))
    await user.click(screen.getByRole('button', { name: /Send invitation/ }))
    await waitFor(() => expect(sent).toBeTruthy())
    expect(sent).toMatchObject({ email: 'chidi@example.com', role: 'editor' })
    expect((sent as { table_access: string[] }).table_access).toContain('tbl_sales')
  })

  it('lets the owner delete the business once its name is typed', async () => {
    const user = userEvent.setup()
    let sent: unknown
    mockApi({
      [`GET ${base}/members/`]: () => members,
      [`GET ${base}/ai-usage/`]: () => usage,
      [`POST ${base}/delete/`]: (init) => {
        sent = JSON.parse(String(init?.body))
        return { id: workspace.id, name: workspace.name, deleted_at: '2026-12-21T10:00:00Z', purge_after: '2027-01-20T10:00:00Z' }
      },
    })
    renderWith(<SettingsPage />)
    await user.click(screen.getByRole('button', { name: /Delete business/ }))
    const confirm = screen.getByRole('button', { name: /Delete business/ })
    expect(confirm).toBeDisabled()
    await user.type(screen.getByLabelText('Type the business name to confirm'), "ade's provisions")
    expect(confirm).toBeEnabled()
    await user.click(confirm)
    await waitFor(() => expect(sent).toEqual({ confirm_name: "ade's provisions" }))
  })

  it('turns the weekly digest off', async () => {
    const user = userEvent.setup()
    let sent: unknown
    mockApi({
      [`GET ${base}/members/`]: () => members,
      [`GET ${base}/ai-usage/`]: () => usage,
      [`GET ${base}/me/`]: () => ({ weekly_digest: true, digest_available: true }),
      [`PATCH ${base}/me/`]: (init) => {
        sent = JSON.parse(String(init?.body))
        return { weekly_digest: false, digest_available: true }
      },
    })
    renderWith(<SettingsPage />)
    const box = await screen.findByRole('checkbox', { name: /Weekly digest/ })
    expect(box).toBeChecked()
    await user.click(box)
    await waitFor(() => expect(sent).toEqual({ weekly_digest: false }))
    await waitFor(() => expect(box).not.toBeChecked())
  })

  it('hides deleting from admins', () => {
    mockApi({ [`GET ${base}/members/`]: () => members, [`GET ${base}/ai-usage/`]: () => usage })
    renderWith(<SettingsPage />, { role: 'admin' })
    expect(screen.queryByRole('button', { name: /Delete business/ })).not.toBeInTheDocument()
  })

  it('shows an editor their own access instead of the members list', () => {
    renderWith(<SettingsPage />, { role: 'editor', table_access: ['tbl_sales'] })
    expect(screen.getByText(/You can see Sales\./)).toBeInTheDocument()
    expect(screen.queryByText('Members and roles')).not.toBeInTheDocument()
  })
})

describe('Recently deleted', () => {
  it('lists deleted businesses and restores one', async () => {
    const user = userEvent.setup()
    let restored = false
    mockApi({
      'GET /api/workspaces/deleted/': () =>
        restored ? [] : [{ id: 'w-2', name: 'Old shop', deleted_at: '2026-12-21T10:00:00Z', purge_after: '2027-01-20T10:00:00Z' }],
      'POST /api/workspaces/w-2/restore/': () => {
        restored = true
        return { ...workspace, id: 'w-2', name: 'Old shop', slug: 'old-shop' }
      },
    })
    renderWith(<RecentlyDeleted />)
    expect(await screen.findByText('Old shop')).toBeInTheDocument()
    expect(screen.getByText('Removed for good on 20 Jan 2027')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Restore/ }))
    await waitFor(() => expect(restored).toBe(true))
  })
})

describe('Per-table access', () => {
  it('shows a limited member only their tables', () => {
    mockApi({ [`GET ${base}/tables/`]: () => [] })
    renderWith(<TablesIndex />, { role: 'editor', table_access: ['tbl_sales'] })
    expect(screen.getByText('Sales')).toBeInTheDocument()
    expect(screen.queryByText('Customers')).not.toBeInTheDocument()
  })
})

describe('Activity', () => {
  it('lists what happened, with links to records and the fields changed', async () => {
    const page: AuditPage = {
      count: 1,
      next: null,
      previous: null,
      results: [
        {
          id: 'e-1',
          kind: 'record_updated',
          summary: 'Edited customer Bisi',
          actor: { id: 1, name: 'Ade' },
          table_id: 'tbl_customers',
          record_id: 'r-1',
          data: { changed: { fld_customer_area: ['Ikeja', 'Yaba'] } },
          created_at: '2026-12-08T10:00:00Z',
        },
      ],
    }
    mockApi({ [`GET ${base}/activity/?`]: () => page })
    renderWith(<ActivityPage />)
    const link = await screen.findByRole('link', { name: 'Edited customer Bisi' })
    expect(link.getAttribute('href')).toMatch(/\/tables\/customers\/r-1$/)
    expect(screen.getByText('Changed Area')).toBeInTheDocument()
  })
})
