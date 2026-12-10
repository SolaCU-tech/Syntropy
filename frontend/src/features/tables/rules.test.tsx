import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { Workspace } from '@/api/client'
import { ToastProvider } from '@/components/toast'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { RulesPage } from './RulesPage'

const sales = retailSSD.tables.find((t) => t.key === 'sales')!
const path = `/api/workspaces/${workspace.id}/tables/${sales.id}/rules/`

const rules = (over: Record<string, unknown> = {}) => ({
  table: { id: sales.id, label: 'Sales' },
  fields: [
    { id: 'f_qty', label: 'Quantity', type: 'integer', rule: null, words: null, origin: null, live: false, can_have_rule: true },
    {
      id: 'f_total',
      label: 'Total',
      type: 'decimal',
      rule: { kind: 'formula' },
      words: 'Quantity × Unit price',
      origin: 'ai',
      live: true,
      check: { status: 'asked', agreed: 5, differed: 0 },
      can_have_rule: true,
      ...over,
    },
  ],
  links: [{ field: 'Product', table: 'Products', fields: ['Unit price'] }],
  linked_here: [],
})

function mockApi(routes: Record<string, () => unknown>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'invalid', message: 'x', details: { formula: ['No route'] } }), { status: 400, headers: { 'Content-Type': 'application/json' } })
    return new Response(JSON.stringify(route()), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderPage(role: Workspace['role'] = 'owner') {
  const current = { ...workspace, role } as Workspace
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ToastProvider>
        <MemoryRouter initialEntries={[`/w/${workspace.slug}/tables/sales/rules`]}>
          <WorkspaceContext.Provider value={{ workspace: current, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
            <Routes>
              <Route path="/w/:slug/tables/:tableKey/rules" element={<RulesPage />} />
            </Routes>
          </WorkspaceContext.Provider>
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

describe('worked-out values in table settings', () => {
  it('shows each rule in plain words with where it came from, and confirms an AI rule', async () => {
    const fetch = mockApi({ [`GET ${path}`]: () => rules(), [`POST ${path}f_total/confirm/`]: () => rules({ origin: 'manual' }) })
    renderPage()
    expect(await screen.findByText(/Worked out: Quantity × Unit price\./)).toBeInTheDocument()
    expect(screen.getByText("AI's reasoning, not yet checked")).toBeInTheDocument()
    expect(screen.getByText(/Your first records are in/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'This is right' }))
    expect(await screen.findByText('Set by you')).toBeInTheDocument()
    expect(fetch.mock.calls.some(([u, i]) => String(u).endsWith('confirm/') && i?.method === 'POST')).toBe(true)
  })

  it('checks a rule in plain words before saving it', async () => {
    mockApi({
      [`GET ${path}`]: () => rules(),
      [`POST ${path}f_qty/preview/`]: () => ({ words: 'Unit price of the product', kind: 'fill' }),
      [`PUT ${path}f_qty/`]: () => rules(),
    })
    renderPage()
    await userEvent.click((await screen.findAllByRole('button', { name: 'Work it out' }))[0])
    await userEvent.click(screen.getByRole('button', { name: 'Unit price' }))
    expect(screen.getByLabelText('How Quantity is worked out')).toHaveValue('=[Product].[Unit price]')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Unit price of the product')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByLabelText('How Quantity is worked out')).not.toBeInTheDocument())
  })

  it('is only for owners and admins', () => {
    renderPage('editor')
    expect(screen.getByText('Only owners and admins can change how values are worked out')).toBeInTheDocument()
  })
})
