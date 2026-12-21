import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Proposal } from '@/api/changes'
import type { Workspace } from '@/api/client'
import { ToastProvider } from '@/components/toast'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { StructurePage } from './StructurePage'

const url = `/api/workspaces/${workspace.id}/changes/`

const retire: Proposal = {
  id: 'p-1',
  kind: 'structure',
  source: 'manual',
  title: 'Retire Notes from Sales',
  explanation: '',
  evidence: [],
  risk: 'medium',
  status: 'pending',
  impact: {
    lines: ['Retires Notes from Sales: it leaves the forms, the table and new imports.'],
    forms: ['The sale form no longer asks for Notes.'],
    reports: [],
    records: { changed: 2, unchanged: 1 },
    tables: [],
    examples: [],
    operations: [{ op: 'retire_field', table: 'tbl_sales', field: 'fld_sale_notes' }],
  },
  error: '',
  later_until: null,
  decided_at: null,
  applied_at: null,
  undone_at: null,
  created_at: '2026-12-21T10:00:00Z',
  can_undo: false,
  undo_blockers: [],
  report_id: null,
}

function mockApi(answer: (body: unknown) => [number, unknown]) {
  const sent: unknown[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    if (`${init?.method} ${String(input)}` !== `POST ${url}`) return new Response('{}', { status: 404 })
    const body = JSON.parse(String(init?.body))
    sent.push(body)
    const [status, data] = answer(body)
    return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  })
  return sent
}

function renderPage(role: Workspace['role'] = 'owner') {
  const current = { ...workspace, role } as Workspace
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ToastProvider>
        <MemoryRouter initialEntries={[`/w/${workspace.slug}/tables/sales/structure`]}>
          <WorkspaceContext.Provider value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
            <Routes>
              <Route path="/w/:slug/tables/:tableKey/structure" element={<StructurePage />} />
            </Routes>
          </WorkspaceContext.Provider>
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

function row(label: string) {
  return screen.getByText(label, { selector: 'p' }).closest('li')!
}

describe('Change structure', () => {
  it('proposes retiring a field and shows the suggestion to approve', async () => {
    const sent = mockApi(() => [201, retire])
    renderPage()
    expect(within(row('Customer')).queryByRole('button', { name: 'Change type' })).not.toBeInTheDocument()
    await userEvent.click(within(row('Notes')).getByRole('button', { name: 'Retire' }))
    await userEvent.click(screen.getByRole('button', { name: 'Check retiring Notes' }))
    await waitFor(() => expect(sent).toEqual([{ operation: { op: 'retire_field', table: 'tbl_sales', field: 'fld_sale_notes' } }]))
    expect(await screen.findByText('Retire Notes from Sales')).toBeInTheDocument()
    expect(screen.getByText(/it leaves the forms/)).toBeInTheDocument()
  })

  it('offers only the types a field can change to, and shows why a change is refused', async () => {
    const sent = mockApi(() => [400, { code: 'change_refused', message: "2 Notes values can't become a whole number, for example 'about 5'." }])
    renderPage()
    await userEvent.click(within(row('Notes')).getByRole('button', { name: 'Change type' }))
    const select = screen.getByRole('combobox', { name: /Make Notes/ })
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Choose a type', 'Whole number', 'Number', 'Money', 'Date', 'Yes or no'])
    await userEvent.selectOptions(select, 'integer')
    await userEvent.click(screen.getByRole('button', { name: 'Check the change' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("can't become a whole number")
    expect(sent).toEqual([{ operation: { op: 'change_type', table: 'tbl_sales', field: 'fld_sale_notes', to: 'integer' } }])
  })

  it('splits fields into a new table named by a text field', async () => {
    const sent = mockApi(() => [201, { ...retire, title: 'Split Notes from Sales into Couriers' }])
    renderPage()
    await userEvent.click(screen.getByRole('button', { name: 'Split fields into a new table' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Name of the new table' }), 'Couriers')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Notes' }))
    await userEvent.click(screen.getByRole('button', { name: 'Check the split' }))
    await waitFor(() =>
      expect(sent).toEqual([{ operation: { op: 'split_table', table: 'tbl_sales', fields: ['fld_sale_notes'], title: 'fld_sale_notes', label: 'Couriers' } }]),
    )
  })

  it('is only for owners and admins', () => {
    renderPage('editor')
    expect(screen.getByText("Only owners and admins can change a table's structure")).toBeInTheDocument()
  })
})
