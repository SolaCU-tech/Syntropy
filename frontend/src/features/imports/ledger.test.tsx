import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Workspace } from '@/api/client'
import type { LedgerCell, LedgerPageDetail } from '@/api/ledgers'
import { WorkspaceContext } from '@/features/workspace/context'
import { visibleTables } from '@/lib/access'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { ImportsPage } from './ImportsPage'
import { LedgerPage } from './LedgerPage'

const base = `/api/workspaces/${workspace.id}`

type Handler = (init?: RequestInit) => unknown

function mockApi(routes: Record<string, Handler>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderAt(path: string) {
  const current = { ...workspace } as Workspace
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: visibleTables(retailSSD, current.table_access) }}>
          <Routes>
            <Route path="/w/:slug/imports" element={<ImportsPage />} />
            <Route path="/w/:slug/imports/ledgers/:pageId" element={<LedgerPage />} />
            <Route path="/w/:slug/imports/:importId" element={<p>Import screen</p>} />
            <Route path="/w/:slug/setup" element={<p>Setup screen</p>} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

const cell = (text: string, value: string | null, flags: LedgerCell['flags'] = []): LedgerCell => ({
  text,
  value,
  sure: flags.length ? 0.4 : 0.95,
  box: [100, 100, 150, 300],
  flags,
  notes: [],
})

function page(over: Partial<LedgerPageDetail> = {}, amount: LedgerCell = cell('5O0', '500', ['check'])): LedgerPageDetail {
  const flagged = amount.flags.length && !amount.checked ? 1 : 0
  return {
    id: 'lp-1',
    name: 'Monday page',
    status: 'ready',
    error: '',
    table_id: 'tbl_sales',
    batch: null,
    width: 1000,
    height: 1400,
    data_import: null,
    source_file: null,
    for_setup: false,
    saved_at: null,
    created_at: '2026-12-21T10:00:00Z',
    reading: {
      table: 'tbl_sales',
      columns: [
        { key: 'c0', heading: 'Date', field: 'fld_sale_date', kind: 'date' },
        { key: 'c1', heading: 'Amount', field: 'fld_sale_total_amount', kind: 'number' },
      ],
      rows: [{ cells: { c0: cell('3/12', '2026-12-03'), c1: amount }, flags: [] }],
      totals: [{ column: 'c1', label: 'Total', text: '500', written: '500', sum: '500', status: 'matches', box: null }],
      notes: '',
      second_reading: true,
      readings_differ: 0,
      flagged,
    },
    ...over,
  }
}

describe('ledger photos', () => {
  it('lists ledger pages on the imports page with an add button', async () => {
    mockApi({
      [`GET ${base}/imports/`]: () => ({ imports: [], setup: null }),
      [`GET ${base}/ledgers/`]: () => [{ ...page(), reading: null }],
    })
    renderAt(`/w/${workspace.slug}/imports`)
    expect(await screen.findByRole('link', { name: 'Monday page' })).toHaveAttribute('href', `/w/${workspace.slug}/imports/ledgers/lp-1`)
    expect(screen.getByText('Ready to check')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add ledger photos/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add a folder/ })).toBeInTheDocument()
  })

  it('adds several photos in one go, one page each, and skips files that are not photos', async () => {
    let n = 0
    const sent: string[] = []
    mockApi({
      [`GET ${base}/imports/`]: () => ({ imports: [], setup: null }),
      [`GET ${base}/ledgers/`]: () => [],
      [`POST ${base}/ledgers/`]: (init) => {
        sent.push(((init!.body as FormData).get('image') as File).name)
        n += 1
        return { ...page({ id: `lp-${n}`, status: 'reading' }), reading: null }
      },
    })
    renderAt(`/w/${workspace.slug}/imports`)
    await screen.findByRole('button', { name: /Add ledger photos/ })
    const photo = (name: string, type = 'image/jpeg') => new File(['x'], name, { type })
    await userEvent.upload(
      screen.getByLabelText('Choose a folder of ledger photos'),
      [photo('page10.jpg'), photo('page2.jpg'), photo('notes.txt', 'text/plain'), photo('page1.png', 'image/png')],
      { applyAccept: false },
    )
    await waitFor(() => expect(sent).toEqual(['page1.png', 'page2.jpg', 'page10.jpg']))
  })

  it('holds the import until flagged cells are checked, then opens the import', async () => {
    let current = page()
    const edits: unknown[] = []
    mockApi({
      [`GET ${base}/ledgers/lp-1/`]: () => current,
      [`PATCH ${base}/ledgers/lp-1/`]: (init) => {
        edits.push(JSON.parse(String(init?.body)))
        current = page({}, { ...cell('5O0', '500', ['check']), checked: true })
        return current
      },
      [`POST ${base}/ledgers/lp-1/import/`]: () => {
        current = page({ status: 'saved', data_import: 'imp-9' }, { ...cell('5O0', '500', ['check']), checked: true })
        return current
      },
    })
    renderAt(`/w/${workspace.slug}/imports/ledgers/lp-1`)
    const go = await screen.findByRole('button', { name: /Continue to import/ })
    expect(go).toBeDisabled()
    expect(screen.getByText(/1 cell needs a look/)).toBeInTheDocument()
    expect(screen.getByText(/Doesn’t match what’s written/)).toBeInTheDocument()
    expect(screen.getByText('Adds up')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Looks right/ }))
    await waitFor(() => expect(edits).toEqual([{ cells: [{ row: 0, column: 'c1', value: '500' }] }]))
    expect(await screen.findByText('Every cell is checked.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: /Continue to import/ })).toBeEnabled())

    await userEvent.click(screen.getByRole('button', { name: /Continue to import/ }))
    expect(await screen.findByText('Import screen')).toBeInTheDocument()
  })

  it('shows a page that is still being read', async () => {
    mockApi({ [`GET ${base}/ledgers/lp-1/`]: () => page({ status: 'reading', reading: null }) })
    renderAt(`/w/${workspace.slug}/imports/ledgers/lp-1`)
    expect(await screen.findByRole('status')).toHaveTextContent(/Reading your page twice/)
  })

  it('during setup, uses a checked page as a setup file instead of an import', async () => {
    const setupPage = (over: Partial<LedgerPageDetail> = {}) => {
      const p = page({ for_setup: true, table_id: '', ...over }, { ...cell('5O0', '500', ['check']), checked: true })
      return { ...p, reading: p.reading && { ...p.reading, table: null, columns: p.reading.columns.map((c) => ({ ...c, field: null })) } }
    }
    let current = setupPage()
    mockApi({
      [`GET ${base}/ledgers/lp-1/`]: () => current,
      [`POST ${base}/ledgers/lp-1/import/`]: () => {
        current = setupPage({ status: 'saved', source_file: 'sf-1' })
        return current
      },
    })
    renderAt(`/w/${workspace.slug}/imports/ledgers/lp-1`)
    const go = await screen.findByRole('button', { name: /Use for setup/ })
    expect(screen.queryByText('These rows go into')).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/Field for/)).not.toBeInTheDocument()
    expect(go).toBeEnabled()
    await userEvent.click(go)
    expect(await screen.findByText('Setup screen')).toBeInTheDocument()
  })
})
