import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Dashboard } from '@/api/dashboards'
import type { Report, ReportRun } from '@/api/reports'
import { ReportsIndex } from '@/features/reports/ReportsIndex'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { DashboardPage } from './DashboardPage'

const base = `/api/workspaces/${workspace.id}`

function makeReport(id: string, title: string, dated: boolean): Report {
  return {
    id,
    title,
    description: '',
    query: { table: 'tbl_sales', measures: [{ agg: 'count' }] },
    date_field: dated ? { field: 'fld_sale_date' } : null,
    default_period: 'all',
    chart: 'number',
    starter_key: '',
    pinned: false,
    schema_version: 1,
    created_by: null,
    created_at: '2026-12-08T10:00:00Z',
    updated_at: '2026-12-08T10:00:00Z',
  }
}

const sales = makeReport('r-1', 'Sales count', true)
const stock = makeReport('r-2', 'Products count', false)
const count = { key: 'm0', label: 'Records', role: 'measure' as const, type: 'integer', field_id: null, table_id: 'tbl_sales', currency: null, scale: null, bucket: null, agg: 'count' }

function run(report: Report, n: number): ReportRun {
  const result = { columns: [count], rows: [{ m0: n }], truncated: false, query: report.query }
  return { report, period: { name: 'all', start: null, end: null }, previous_period: null, result, totals: result, previous_totals: null }
}

const dashboard: Dashboard = {
  id: 'd-1',
  title: 'Monday',
  description: '',
  period: 'this_month',
  tiles: [{ report: 'r-1', x: 0, y: 0, w: 6, h: 4 }],
  created_by: null,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:00:00Z',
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

function body(init?: RequestInit) {
  return JSON.parse(String(init?.body ?? '{}'))
}

function renderAt(path: string, role: typeof workspace.role = 'owner') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace: { ...workspace, role }, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
          <Routes>
            <Route path="/w/:slug/reports" element={<ReportsIndex />} />
            <Route path="/w/:slug/dashboards/:dashboardId" element={<DashboardPage />} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Dashboards', () => {
  it('runs every dated report for the dashboard date range and saves a new range', async () => {
    const periods: string[] = []
    const fetch = mockApi({
      [`GET ${base}/dashboards/d-1/`]: () => dashboard,
      [`GET ${base}/reports/`]: () => [sales, stock],
      [`POST ${base}/reports/r-1/run/`]: (init) => {
        periods.push(body(init).period)
        return run(sales, 42)
      },
      [`PATCH ${base}/dashboards/d-1/`]: (init) => ({ ...dashboard, ...body(init) }),
    })
    renderAt('/w/ades-provisions/dashboards/d-1')
    expect(await screen.findByRole('heading', { name: 'Monday' })).toBeInTheDocument()
    expect(await screen.findByText('42')).toBeInTheDocument()
    expect(periods).toEqual(['this_month'])
    await userEvent.selectOptions(screen.getByLabelText('Date range'), 'last_month')
    await waitFor(() => expect(periods).toContain('last_month'))
    const patch = fetch.mock.calls.find(([input, init]) => String(input) === `${base}/dashboards/d-1/` && init?.method === 'PATCH')
    expect(body(patch?.[1])).toEqual({ period: 'last_month' })
  })

  it('adds a report and saves the layout; viewers only look', async () => {
    const fetch = mockApi({
      [`GET ${base}/dashboards/d-1/`]: () => dashboard,
      [`GET ${base}/reports/`]: () => [sales, stock],
      [`POST ${base}/reports/r-1/run/`]: () => run(sales, 42),
      [`POST ${base}/reports/r-2/run/`]: (init) => {
        expect(body(init).period).toBe('all') // no date, so the range doesn't apply
        return run(stock, 7)
      },
      [`PATCH ${base}/dashboards/d-1/`]: (init) => ({ ...dashboard, ...body(init) }),
    })
    renderAt('/w/ades-provisions/dashboards/d-1')
    await userEvent.click(await screen.findByRole('button', { name: /arrange/i }))
    await userEvent.selectOptions(screen.getByLabelText('Report to add'), 'r-2')
    await userEvent.click(screen.getByRole('button', { name: /^add$/i }))
    expect(await screen.findByText('7')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /save layout/i }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /save layout/i })).not.toBeInTheDocument())
    const patch = fetch.mock.calls.find(([input, init]) => String(input) === `${base}/dashboards/d-1/` && init?.method === 'PATCH')
    expect(body(patch?.[1]).tiles).toEqual([
      { report: 'r-1', x: 0, y: 0, w: 6, h: 4 },
      { report: 'r-2', x: 0, y: 4, w: 6, h: 5 },
    ])
  })

  it('hides arranging from viewers', async () => {
    mockApi({
      [`GET ${base}/dashboards/d-1/`]: () => dashboard,
      [`GET ${base}/reports/`]: () => [sales],
      [`POST ${base}/reports/r-1/run/`]: () => run(sales, 42),
    })
    renderAt('/w/ades-provisions/dashboards/d-1', 'viewer')
    expect(await screen.findByText('42')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /arrange/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /delete dashboard/i })).not.toBeInTheDocument()
  })

  it('starts a new dashboard from Reports', async () => {
    mockApi({
      [`GET ${base}/dashboards/`]: () => [],
      [`GET ${base}/reports/`]: () => [sales],
      [`POST ${base}/dashboards/`]: (init) => ({ ...dashboard, id: 'd-2', tiles: [], title: body(init).title }),
      [`GET ${base}/dashboards/d-2/`]: () => ({ ...dashboard, id: 'd-2', tiles: [], title: 'Month end' }),
    })
    renderAt('/w/ades-provisions/reports')
    await userEvent.click(await screen.findByRole('button', { name: /new dashboard/i }))
    await userEvent.type(screen.getByLabelText('Dashboard name'), 'Month end')
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByRole('heading', { name: 'Month end' })).toBeInTheDocument()
    expect(screen.getByText('No reports on this dashboard yet')).toBeInTheDocument()
  })
})
