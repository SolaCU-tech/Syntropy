import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Workspace } from '@/api/client'
import type { ImportDetail, ImportList } from '@/api/imports'
import { NewReportPage } from '@/features/reports/ReportBuilder'
import { WorkspaceContext } from '@/features/workspace/context'
import { visibleTables } from '@/lib/access'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { ImportPage } from './ImportPage'
import { ImportsPage } from './ImportsPage'

const base = `/api/workspaces/${workspace.id}`

function mockApi(routes: Record<string, (init?: RequestInit) => unknown>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderAt(path: string, ws: Partial<Workspace> = {}) {
  const current = { ...workspace, ...ws } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: visibleTables(retailSSD, current.table_access) }}>
          <Routes>
            <Route path="/w/:slug/imports" element={<ImportsPage />} />
            <Route path="/w/:slug/imports/:importId" element={<ImportPage />} />
            <Route path="/w/:slug/reports/new" element={<NewReportPage />} />
            <Route path="/w/:slug/reports/:reportId" element={<p>Report page</p>} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

const counts = { rows: 2, ready: 1, skipped: 0, duplicates: 0, new_linked: 0, open: 1, missing_required: 0 }

const draft: ImportDetail = {
  id: 'imp-1',
  status: 'draft',
  file_name: 'december.csv',
  sheet: 'december',
  table_id: 'tbl_sales',
  table_label: 'Sales',
  counts,
  report: null,
  error: '',
  created_by: 'Ade',
  created_at: '2026-12-09T10:00:00Z',
  finished_at: null,
  sheets: [{ name: 'december', row_count: 2 }],
  columns: [
    { header: 'Date', field_id: 'fld_sale_date', samples: ['02/12/2026'] },
    { header: 'Customer', field_id: 'fld_sale_customer', samples: ['Mrs Bello'] },
    { header: 'Qty', field_id: '', samples: ['2'] },
  ],
  fields: [
    { id: 'fld_sale_date', label: 'Date', type: 'date', required: true },
    { id: 'fld_sale_customer', label: 'Customer', type: 'reference', required: false },
    { id: 'fld_sale_quantity', label: 'Quantity', type: 'integer', required: true },
  ],
  tables: [
    { id: 'tbl_customers', label: 'Customers' },
    { id: 'tbl_sales', label: 'Sales' },
  ],
  missing_required: ['Quantity'],
  groups: [
    {
      kind: 'orphan_link',
      group_key: 'fld_sale_customer',
      title: "Names that don't match: Customer",
      severity: 'must_decide',
      open: 1,
      total: 1,
      choices: ['add_record', 'skip_row', 'empty'],
      items: [
        {
          id: 'orphan_link|fld_sale_customer|mrs bello',
          kind: 'orphan_link',
          severity: 'must_decide',
          group_key: 'fld_sale_customer',
          message: "'Mrs Bello' in 'Customer' doesn't match any of your customers.",
          table_id: 'tbl_sales',
          field_id: 'fld_sale_customer',
          source_file: 'december.csv',
          source_sheet: 'december',
          source_row: 3,
          choices: ['add_record', 'skip_row', 'empty'],
          payload: { value: 'Mrs Bello', target_table: 'tbl_customers' },
          undoable: false,
          status: 'open',
          resolution: null,
        },
      ],
    },
  ],
  assumptions: [],
  preview: { columns: ['Date', 'Customer'], rows: [{ row: 2, cells: ['02/12/2026', 'Customer 1'], state: 'ready' }] },
  can_run: false,
}

describe('Imports', () => {
  it('lists earlier imports and the setup import', async () => {
    const list: ImportList = {
      imports: [{ ...draft, status: 'done', report: { tables: { tbl_sales: 2 }, added: 2, new_linked: 1, duplicates: 0, skipped: 1, rows: 3, problems: [] } }],
      setup: { files: ['ade_sales_2026.xlsx'], records: 120, at: '2026-12-01T10:00:00Z', by: 'Ade' },
    }
    mockApi({ [`GET ${base}/imports/`]: () => list })
    renderAt('/w/ades-provisions/imports')
    expect(await screen.findByRole('link', { name: 'december.csv' })).toBeInTheDocument()
    expect(screen.getByText(/2 added to Sales · 1 new linked records · 1 left out/)).toBeInTheDocument()
    expect(screen.getByText(/120 records from ade_sales_2026.xlsx/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add a file/ })).toBeInTheDocument()
  })

  it('is only for the owner and admins', () => {
    const fetch = mockApi({})
    renderAt('/w/ades-provisions/imports', { role: 'editor' })
    expect(screen.getByText('Only the owner or an admin can add files')).toBeInTheDocument()
    expect(fetch).not.toHaveBeenCalled()
  })

  it('maps a column, decides a name and imports', async () => {
    const user = userEvent.setup()
    const sent: unknown[] = []
    let current = draft
    mockApi({
      [`GET ${base}/imports/imp-1/`]: () => current,
      [`PATCH ${base}/imports/imp-1/`]: (init) => {
        sent.push(JSON.parse(String(init?.body)))
        current = { ...current, missing_required: [], columns: current.columns.map((c) => (c.header === 'Qty' ? { ...c, field_id: 'fld_sale_quantity' } : c)) }
        return current
      },
      [`POST ${base}/imports/imp-1/decisions/`]: (init) => {
        sent.push(JSON.parse(String(init?.body)))
        current = { ...current, groups: [], counts: { ...counts, open: 0, new_linked: 1 }, can_run: true }
        return current
      },
      [`POST ${base}/imports/imp-1/run/`]: () => {
        current = { ...current, status: 'queued' }
        return current
      },
    })
    renderAt('/w/ades-provisions/imports/imp-1')
    expect(await screen.findByRole('heading', { name: 'december.csv' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('needs Quantity')
    const importButton = screen.getByRole('button', { name: /Import 1 record/ })
    expect(importButton).toBeDisabled()

    await user.selectOptions(screen.getByRole('combobox', { name: 'Field for Qty' }), 'fld_sale_quantity')
    await waitFor(() => expect(sent[0]).toEqual({ columns: { Date: 'fld_sale_date', Customer: 'fld_sale_customer', Qty: 'fld_sale_quantity' } }))

    const group = screen.getByText("Names that don't match: Customer").closest('div')!.parentElement!
    await user.click(within(group).getByRole('button', { name: 'Add it as new' }))
    await waitFor(() => expect(sent[1]).toEqual({ decisions: [{ item: 'orphan_link|fld_sale_customer|mrs bello', choice: 'add_record' }] }))

    await user.click(await screen.findByRole('button', { name: /Import 2 records/ }))
    expect(await screen.findByRole('status')).toHaveTextContent('Bringing in your rows')
  })

  it('shows the result of a finished import', async () => {
    const done: ImportDetail = {
      ...draft,
      status: 'done',
      report: { tables: { tbl_sales: 1 }, added: 1, new_linked: 0, duplicates: 1, skipped: 1, rows: 3, problems: [{ row: 4, table: 'Sales', message: 'Quantity: Enter a whole number.' }] },
    }
    mockApi({ [`GET ${base}/imports/imp-1/`]: () => done })
    renderAt('/w/ades-provisions/imports/imp-1')
    expect(await screen.findByText('1 record added to Sales')).toBeInTheDocument()
    expect(screen.getByText(/already in Sales/)).toBeInTheDocument()
    expect(screen.getByText('Row 4: Quantity: Enter a whole number.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Sales' })).toHaveAttribute('href', '/w/ades-provisions/tables/sales')
  })
})

describe('New report', () => {
  it('previews and saves a custom report', async () => {
    const user = userEvent.setup()
    let saved: Record<string, unknown> | undefined
    const result = { columns: [{ key: 'm0', label: 'Count', role: 'measure', type: 'integer', field_id: null, table_id: 'tbl_sales', currency: null, scale: null, bucket: null, agg: 'count' }], rows: [{ m0: 12 }], truncated: false, query: {} }
    mockApi({
      [`POST ${base}/query/`]: () => result,
      [`POST ${base}/reports/`]: (init) => {
        saved = JSON.parse(String(init?.body))
        return { id: 'r-9', ...saved }
      },
    })
    renderAt('/w/ades-provisions/reports/new')
    await user.type(screen.getByLabelText('Title'), 'Sales count')
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('12')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Save report/ }))
    expect(await screen.findByText('Report page')).toBeInTheDocument()
    expect(saved).toMatchObject({ title: 'Sales count', chart: 'auto', pinned: false })
    expect(saved?.query).toMatchObject({ table: expect.any(String) })
  })

  it("isn't offered to viewers", () => {
    mockApi({})
    renderAt('/w/ades-provisions/reports/new', { role: 'viewer' })
    expect(screen.getByText("Viewers can't make reports")).toBeInTheDocument()
  })
})
