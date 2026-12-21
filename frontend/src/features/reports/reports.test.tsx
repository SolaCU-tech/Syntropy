import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Report, ReportRun } from '@/api/reports'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { ReportPage } from './ReportPage'
import { ReportsIndex } from './ReportsIndex'

const base = `/api/workspaces/${workspace.id}`

const report: Report = {
  id: 'r-1',
  title: 'Who owes you',
  description: 'Unpaid and part-paid sales by customer.',
  query: {
    table: 'tbl_sales',
    group_by: [{ field: 'fld_sale_customer' }],
    measures: [{ agg: 'sum', field: 'fld_sale_total_amount' }],
  },
  date_field: { field: 'fld_sale_date' },
  default_period: 'this_month',
  chart: 'bar',
  starter_key: 'who_owes_you',
  pinned: false,
  schema_version: 1,
  created_by: null,
  created_at: '2026-12-08T10:00:00Z',
  updated_at: '2026-12-08T10:00:00Z',
}

const money = { field_id: 'fld_sale_total_amount', table_id: 'tbl_sales', currency: 'NGN', scale: 2, bucket: null, agg: 'sum' }
const measure = { key: 'm0', label: 'Total amount', role: 'measure' as const, type: 'money', ...money }

const run: ReportRun = {
  report,
  period: { name: 'this_month', start: '2026-12-01', end: '2026-12-31' },
  previous_period: { name: 'this_month', start: '2026-11-01', end: '2026-11-30' },
  result: {
    columns: [
      { key: 'g0', label: 'Customer', role: 'dimension', type: 'reference', field_id: 'fld_sale_customer', table_id: 'tbl_customers', currency: null, scale: null, bucket: null, agg: null },
      measure,
    ],
    rows: [{ g0: { id: 'c-1', title: 'Mama Nkechi' }, m0: '45000.00' }],
    truncated: false,
    query: report.query,
  },
  totals: { columns: [measure], rows: [{ m0: '45000.00' }], truncated: false, query: {} },
  previous_totals: { columns: [measure], rows: [{ m0: '30000.00' }], truncated: false, query: {} },
}

function mockApi(routes: Record<string, (init?: RequestInit) => unknown>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderAt(path: string, role: typeof workspace.role = 'owner') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace: { ...workspace, role }, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
          <Routes>
            <Route path="/w/:slug/reports" element={<ReportsIndex />} />
            <Route path="/w/:slug/reports/:reportId" element={<ReportPage />} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Reports', () => {
  it('lists reports and pins one to Home', async () => {
    const fetch = mockApi({
      [`GET ${base}/reports/`]: () => [report],
      [`PATCH ${base}/reports/r-1/`]: (init) => ({ ...report, ...JSON.parse(String(init?.body)) }),
    })
    renderAt('/w/ades-provisions/reports')
    expect(await screen.findByRole('link', { name: 'Who owes you' })).toHaveAttribute('href', '/w/ades-provisions/reports/r-1')
    await userEvent.click(screen.getByRole('button', { name: /pin to home/i }))
    expect(await screen.findByRole('button', { name: /unpin from home/i })).toBeInTheDocument()
    const patch = fetch.mock.calls.find(([, init]) => init?.method === 'PATCH')
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ pinned: true })
  })

  it('runs a report with its default range, shows the KPI change and links rows to records', async () => {
    const fetch = mockApi({
      [`GET ${base}/reports/r-1/`]: () => report,
      [`POST ${base}/reports/r-1/run/`]: () => run,
    })
    renderAt('/w/ades-provisions/reports/r-1')
    expect(await screen.findByText(/up 50%/i)).toBeInTheDocument()
    const row = await screen.findByRole('link', { name: 'Mama Nkechi' })
    const href = decodeURIComponent(row.getAttribute('href')!)
    expect(href).toContain('/w/ades-provisions/tables/sales?filter=')
    expect(href).toContain('"field":"fld_sale_customer","op":"eq","value":"c-1"')
    expect(href).toContain('"field":"fld_sale_date","op":"lt","value":"2027-01-01"')
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ period: 'this_month', compare: true })

    await userEvent.selectOptions(screen.getByLabelText('Date range'), 'last_year')
    await waitFor(() =>
      expect(fetch.mock.calls.some(([, init]) => init?.method === 'POST' && String(init.body).includes('last_year'))).toBe(true),
    )
  })

  it('exports the report for the chosen range, for owners and admins only', async () => {
    const fetch = mockApi({
      [`GET ${base}/reports/r-1/`]: () => report,
      [`POST ${base}/reports/r-1/run/`]: () => run,
    })
    const exportUrl = `${base}/reports/r-1/export/pdf/?period=this_month`
    const original = fetch.getMockImplementation()!
    fetch.mockImplementation(async (input, init) =>
      String(input) === exportUrl
        ? new Response('%PDF-1.4', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="who-owes-you.pdf"' } })
        : original(input, init),
    )
    URL.createObjectURL = vi.fn(() => 'blob:report')
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    renderAt('/w/ades-provisions/reports/r-1')
    await userEvent.click(await screen.findByRole('button', { name: 'Export this report to PDF' }))
    await waitFor(() => expect(click).toHaveBeenCalled())
    expect(fetch.mock.calls.some(([input]) => String(input) === exportUrl)).toBe(true)
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe('who-owes-you.pdf')
  })

  it('shows editors no export buttons', async () => {
    mockApi({
      [`GET ${base}/reports/r-1/`]: () => report,
      [`POST ${base}/reports/r-1/run/`]: () => run,
    })
    renderAt('/w/ades-provisions/reports/r-1', 'editor')
    expect(await screen.findByText(/up 50%/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /export/i })).not.toBeInTheDocument()
  })
})
