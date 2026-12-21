import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { QueryColumn, Report, ReportRun } from '@/api/reports'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { NewReportPage } from './ReportBuilder'
import { ReportPage } from './ReportPage'

const base = `/api/workspaces/${workspace.id}`

const col = (over: Partial<QueryColumn>): QueryColumn => ({
  key: 'g0',
  label: '',
  role: 'dimension',
  type: 'enum',
  field_id: null,
  table_id: 'tbl_sales',
  currency: null,
  scale: null,
  bucket: null,
  agg: null,
  ...over,
})

const status = col({ key: 'g0', label: 'Payment', field_id: 'fld_sale_payment_status' })
const method = col({ key: 'g1', label: 'Paid by', field_id: 'fld_sale_payment_method' })
const total = col({ key: 'm0', label: 'Total', role: 'measure', type: 'money', currency: 'NGN', scale: 2, field_id: 'fld_sale_total_amount', agg: 'sum' })
const share = col({ key: 'c0', label: 'Share paid', role: 'measure', type: 'percent', scale: 4, agg: 'calc', field_id: null, table_id: null })

const report: Report = {
  id: 'r-1',
  title: 'Sales by status and how paid',
  description: '',
  query: { table: 'tbl_sales', group_by: [{ field: 'fld_sale_payment_status' }, { field: 'fld_sale_payment_method' }], measures: [{ agg: 'sum', field: 'fld_sale_total_amount' }] },
  date_field: null,
  default_period: 'all',
  chart: 'pivot',
  starter_key: '',
  pinned: false,
  schema_version: 1,
  created_by: null,
  created_at: '2026-12-08T10:00:00Z',
  updated_at: '2026-12-08T10:00:00Z',
}

const margin = (dim: QueryColumn, rows: Record<string, unknown>[]) => ({ columns: [{ ...dim, key: 'g0' }, total, share], rows, truncated: false, query: {} })

const run: ReportRun = {
  report,
  period: { name: 'all', start: null, end: null },
  previous_period: null,
  result: {
    columns: [status, method, total, share],
    rows: [
      { g0: 'paid', g1: 'cash', m0: '1000.00', c0: '1.0000' },
      { g0: 'unpaid', g1: 'cash', m0: '4000.00', c0: '0.0000' },
      { g0: 'unpaid', g1: 'transfer', m0: '3000.00', c0: '0.0000' },
    ],
    truncated: false,
    query: report.query,
  },
  totals: { columns: [total, share], rows: [{ m0: '8000.00', c0: '0.1250' }], truncated: false, query: {} },
  previous_totals: null,
  margins: {
    rows: margin(status, [
      { g0: 'paid', m0: '1000.00', c0: '1.0000' },
      { g0: 'unpaid', m0: '7000.00', c0: '0.0000' },
    ]),
    columns: margin(method, [
      { g0: 'cash', m0: '5000.00', c0: '0.2000' },
      { g0: 'transfer', m0: '3000.00', c0: '0.0000' },
    ]),
  },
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
            <Route path="/w/:slug/reports/new" element={<NewReportPage />} />
            <Route path="/w/:slug/reports/:reportId" element={<ReportPage />} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('advanced reports', () => {
  it('shows a cross-table with totals from the server, and a measure to pick', async () => {
    mockApi({
      [`GET ${base}/reports/r-1/`]: () => report,
      [`POST ${base}/reports/r-1/run/`]: () => run,
      [`GET ${base}/reports/r-1/schedule/`]: () => ({ frequency: null }),
    })
    renderAt(`/w/${workspace.slug}/reports/r-1`)
    const table = await screen.findByRole('table', { name: 'Total by Payment and Paid by' })
    const rows = within(table).getAllByRole('row')
    expect(rows.map((r) => r.textContent)).toEqual([
      'Payment \\ Paid byCashBank transferTotal',
      'Paid₦1,000.00₦1,000.00',
      'Owing₦4,000.00₦3,000.00₦7,000.00',
      'Total₦5,000.00₦3,000.00₦8,000.00',
    ])
    await userEvent.selectOptions(screen.getByLabelText('Show'), 'c0')
    const shares = within(screen.getByRole('table', { name: 'Share paid by Payment and Paid by' })).getAllByRole('row')
    expect(shares[3].textContent).toBe('Total20.00%0.00%12.50%')
  })

  it('lets an owner ask for the report by email', async () => {
    const sent: unknown[] = []
    mockApi({
      [`GET ${base}/reports/r-1/`]: () => report,
      [`POST ${base}/reports/r-1/run/`]: () => run,
      [`GET ${base}/reports/r-1/schedule/`]: () => ({ frequency: null }),
      [`PUT ${base}/reports/r-1/schedule/`]: (init) => {
        const body = JSON.parse(String(init?.body))
        sent.push(body)
        return body
      },
    })
    renderAt(`/w/${workspace.slug}/reports/r-1`)
    await userEvent.selectOptions(await screen.findByLabelText('Email me this report'), 'weekly')
    await waitFor(() => expect(sent).toEqual([{ frequency: 'weekly' }]))
    expect(await screen.findByText('Sent to your email with every row as a CSV file.')).toBeInTheDocument()
  })

  it('offers no email to an editor', async () => {
    mockApi({ [`GET ${base}/reports/r-1/`]: () => report, [`POST ${base}/reports/r-1/run/`]: () => run })
    renderAt(`/w/${workspace.slug}/reports/r-1`, 'editor')
    await screen.findByRole('table', { name: /by Payment and Paid by/ })
    expect(screen.queryByLabelText('Email me this report')).not.toBeInTheDocument()
  })

  it('adds a worked-out measure to a new report', async () => {
    const queries: unknown[] = []
    mockApi({
      [`POST ${base}/query/`]: (init) => {
        queries.push(JSON.parse(String(init?.body)))
        return { ...run.totals, columns: [col({ key: 'm0', label: 'Number of sales', role: 'measure', type: 'count', agg: 'count' }), share], rows: [{ m0: 4, c0: '0.0400' }] }
      },
    })
    renderAt(`/w/${workspace.slug}/reports/new`)
    await userEvent.click(screen.getByRole('button', { name: /Add a worked-out measure/ }))
    const name = screen.getByLabelText('Name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Per hundred')
    expect(screen.getByLabelText('How')).toHaveValue('/')
    await userEvent.selectOptions(screen.getByLabelText('Shown as'), 'percent')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    await waitFor(() => expect(queries).toHaveLength(1))
    expect((queries[0] as { query: { calcs: unknown } }).query.calcs).toEqual([
      { label: 'Per hundred', format: 'percent', expr: { op: '/', left: { measure: 0 }, right: { number: '100' } } },
    ])
    expect(await screen.findByText('4.00%')).toBeInTheDocument()
  })
})
