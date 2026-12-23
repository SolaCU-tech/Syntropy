import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Workspace } from '@/api/client'
import type { LedgerBatch } from '@/api/ledgers'
import { WorkspaceContext } from '@/features/workspace/context'
import { visibleTables } from '@/lib/access'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { PhotoReview } from './PhotoReview'

const base = `/api/workspaces/${workspace.id}/ledgers/batches/b-1/`

function mockApi(routes: Record<string, (init?: RequestInit) => unknown>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderReview() {
  const current = { ...workspace } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/w/${workspace.slug}/imports/photos/b-1`]}>
        <WorkspaceContext.Provider value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: visibleTables(retailSSD, current.table_access) }}>
          <Routes>
            <Route path="/w/:slug/imports/photos/:batch" element={<PhotoReview />} />
            <Route path="/w/:slug/imports/:importId" element={<p>Import screen</p>} />
            <Route path="/w/:slug/setup" element={<p>Setup screen</p>} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

const pages = [
  { id: 'p1', name: 'page1.jpg', status: 'ready', error: '', width: 1000, height: 1400, rows: 12, flagged: 1 },
  { id: 'p2', name: 'page2.jpg', status: 'ready', error: '', width: 1000, height: 1400, rows: 10, flagged: 0 },
]

function batch(over: Partial<LedgerBatch> = {}): LedgerBatch {
  return {
    batch: 'b-1',
    for_setup: false,
    pages,
    reading: 0,
    flagged: 1,
    items: [
      {
        page: 'p1',
        page_name: 'page1.jpg',
        row: 3,
        column: 'c1',
        heading: 'Amount',
        kind: 'number',
        text: '5O0',
        value: '500',
        second: '600',
        flags: ['readings_differ'],
        notes: [],
        box: [100, 100, 140, 300],
        cells: {},
      },
    ],
    table: 'tbl_sales',
    columns: [{ heading: 'Amount', field: 'fld_sale_total_amount', kind: 'number' }],
    ready: false,
    saved: false,
    source_files: [],
    imports: [],
    ...over,
  } as LedgerBatch
}

describe('photo review', () => {
  it('shows only flagged cells beside their photo, then goes on to the data review', async () => {
    let current = batch()
    const edits: unknown[] = []
    mockApi({
      [`GET ${base}`]: () => current,
      [`PATCH ${base}`]: (init) => {
        edits.push(JSON.parse(String(init?.body)))
        current = batch({ items: [], flagged: 0, ready: true, pages: pages.map((p) => ({ ...p, flagged: 0 })) })
        return current
      },
      [`POST ${base}continue/`]: () => {
        current = batch({ items: [], flagged: 0, saved: true, imports: ['imp-1'] })
        return current
      },
    })
    renderReview()
    expect(await screen.findByRole('heading', { name: 'Your ledger photos' })).toBeInTheDocument()
    expect(screen.getByText('2 pages · 1 thing to look at')).toBeInTheDocument()
    // The clean page has no card; the flagged page is outlined in the strip.
    expect(screen.getByLabelText('page2.jpg: read cleanly')).toBeInTheDocument()
    expect(screen.getByLabelText('page1.jpg: 1 to look at')).toBeInTheDocument()
    const card = screen.getByRole('region', { name: 'page1.jpg' })
    expect(within(card).getByText(/The two readings differ/)).toBeInTheDocument()
    expect(within(card).getByRole('img', { name: /Amount, row 4 of page1.jpg/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Continue to the data/ })).toBeDisabled()

    await userEvent.click(within(card).getByRole('button', { name: /The other reading says 600/ }))
    await userEvent.click(within(card).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(edits).toEqual([{ cells: [{ page: 'p1', row: 3, column: 'c1', value: '600' }] }]))
    expect(await screen.findByText('Nothing on your photos needs you')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Continue to the data/ }))
    expect(await screen.findByText('Import screen')).toBeInTheDocument()
  })

  it('during setup, hides the table choice and returns to setup', async () => {
    let current = batch({ for_setup: true, table: null, items: [], flagged: 0, ready: true })
    mockApi({
      [`GET ${base}`]: () => current,
      [`POST ${base}continue/`]: () => {
        current = { ...current, saved: true, source_files: ['sf-1'] }
        return current
      },
    })
    renderReview()
    await screen.findByText('Nothing on your photos needs you')
    expect(screen.queryByText('These rows go into')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Continue to the data/ }))
    expect(await screen.findByText('Setup screen')).toBeInTheDocument()
  })
})
