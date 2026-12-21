import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Proposal, Quality } from '@/api/changes'
import type { Workspace } from '@/api/client'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { SuggestionsPage } from './SuggestionsPage'

const base = `/api/workspaces/${workspace.id}`

const proposal: Proposal = {
  id: 'p-1',
  kind: 'data_fix',
  source: 'detector:duplicates',
  title: 'Merge Mama Nkechi and mama nkechi in Customers',
  explanation: 'These Customers records look like one record entered more than once.',
  evidence: ['2 records are named Mama Nkechi / mama nkechi.'],
  risk: 'medium',
  status: 'pending',
  impact: {
    lines: ['Keeps Mama Nkechi in Customers and removes mama nkechi.', '3 linked records move to Mama Nkechi.'],
    forms: [],
    reports: [{ id: 'r-1', title: 'Who owes you' }],
    records: { changed: 5, unchanged: 20 },
    tables: [{ id: 'tbl_customers', label: 'Customers', new: false, before: ['Name', 'Phone'], after: ['Name', 'Phone'] }],
    examples: [{ table: 'Customers', record_id: 'c-1', record: 'Mama Nkechi', field: 'Phone', before: '(empty)', after: '08031111111' }],
    operations: [{ op: 'merge_records', table: 'tbl_customers', keep: 'c-1', merge: ['c-2'] }],
  },
  error: '',
  later_until: null,
  decided_at: null,
  applied_at: null,
  undone_at: null,
  created_at: '2026-12-20T10:00:00Z',
  can_undo: false,
  undo_blockers: [],
  report_id: null,
}

const quality: Quality = {
  tables: [
    {
      id: 'tbl_customers',
      key: 'customers',
      label: 'Customers',
      records: 25,
      checked: 25,
      findings: [
        { kind: 'duplicates', text: '2 Customers records look like the same thing entered twice.', count: 2, proposals: ['p-1'] },
        {
          kind: 'missing',
          text: '1 Customers records have no Phone, though 24 of 25 have one.',
          count: 1,
          field_id: 'fld_customer_phone',
          field: 'Phone',
          filter: { all: [{ field: 'fld_customer_phone', op: 'is_empty' }] },
          proposals: [],
        },
      ],
    },
  ],
}

function mockApi(routes: Record<string, (init?: RequestInit) => [number, unknown]>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const [status, body] = routes[key]?.(init) ?? [404, { code: 'not_found', message: key }]
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderPage(role: Workspace['role'] = 'owner', path = '/w/ades-provisions/suggestions') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace: { ...workspace, role }, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
          <Routes>
            <Route path="/w/:slug/suggestions" element={<SuggestionsPage />} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Suggestions', () => {
  it('shows the evidence, opens the before/after view and applies the change', async () => {
    const fetch = mockApi({
      [`GET ${base}/changes/?status=open`]: () => [200, [proposal]],
      [`POST ${base}/changes/p-1/approve/`]: () => [200, { ...proposal, status: 'applied', applied_at: '2026-12-20T11:00:00Z', can_undo: true }],
    })
    renderPage()
    expect(await screen.findByText('2 records are named Mama Nkechi / mama nkechi.')).toBeInTheDocument()
    expect(screen.getByText('Medium risk')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /approve/i }))
    expect(screen.getByRole('cell', { name: /08031111111/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Who owes you' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /apply this change/i }))
    expect(await screen.findByText('Applied')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /undo/i })).toBeInTheDocument()
    expect(fetch.mock.calls.some(([input, init]) => String(input) === `${base}/changes/p-1/approve/` && init?.method === 'POST')).toBe(true)
  })

  it('links an approved report idea to its report', async () => {
    const idea: Proposal = { ...proposal, id: 'p-2', kind: 'report', title: 'Save a report: Sales this month' }
    mockApi({
      [`GET ${base}/changes/?status=open`]: () => [200, [idea]],
      [`POST ${base}/changes/p-2/approve/`]: () => [200, { ...idea, status: 'applied', applied_at: '2026-12-20T11:00:00Z', report_id: 'r-9' }],
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /approve/i }))
    await userEvent.click(screen.getByRole('button', { name: /apply this change/i }))
    expect(await screen.findByRole('link', { name: 'Open the report' })).toHaveAttribute('href', '/w/ades-provisions/reports/r-9')
  })

  it('shows the new preview when the structure moved since', async () => {
    const moved = { ...proposal, impact: { ...proposal.impact, lines: ['Keeps Mama Nkechi and removes two others.'] } }
    mockApi({
      [`GET ${base}/changes/?status=open`]: () => [200, [proposal]],
      [`POST ${base}/changes/p-1/approve/`]: () => [
        409,
        { code: 'structure_changed', message: 'The structure changed since this was suggested.', proposal: moved },
      ],
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /approve/i }))
    await userEvent.click(screen.getByRole('button', { name: /apply this change/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The structure changed')
    expect(screen.getByText('Keeps Mama Nkechi and removes two others.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /apply this change/i })).toBeInTheDocument()
  })

  it('lets admins set a suggestion aside but not approve it', async () => {
    mockApi({ [`GET ${base}/changes/?status=open`]: () => [200, [proposal]] })
    renderPage('admin')
    expect(await screen.findByText(proposal.title)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /later/i })).toBeInTheDocument()
  })

  it('shows the data-quality panel with links to the records and the fix', async () => {
    mockApi({
      [`GET ${base}/quality/`]: () => [200, quality],
      [`GET ${base}/changes/?status=open`]: () => [200, [proposal]],
    })
    renderPage('owner', '/w/ades-provisions/suggestions?tab=quality')
    expect(await screen.findByText(/have no Phone/)).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Show these records' })
    expect(decodeURIComponent(link.getAttribute('href')!)).toBe(
      '/w/ades-provisions/tables/customers?filter={"all":[{"field":"fld_customer_phone","op":"is_empty"}]}',
    )
    await userEvent.click(screen.getByRole('button', { name: /see the suggested fix/i }))
    await waitFor(() => expect(screen.getByText(proposal.title)).toBeInTheDocument())
  })

  it('tells editors the page is for owners and admins', () => {
    renderPage('editor')
    expect(screen.getByText('Suggestions are for owners and admins')).toBeInTheDocument()
  })
})
