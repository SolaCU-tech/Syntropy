import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'

import { insightKeys, linkPath, type Insight, type Kpi } from '@/api/insights'
import type { Workspace } from '@/api/client'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { InsightCard } from './InsightCard'
import { KpiRow } from './KpiRow'

const card: Insight = {
  id: 'i-1',
  kind: 'debtors',
  title: 'Money owed to you',
  sentence: '2 customers owe you ₦15,000. Customer 1 owes the most: ₦10,000.',
  phrased: false,
  numbers: {
    total: { value: '15000.00', type: 'money', currency: 'NGN', text: '₦15,000' },
    count: { value: 2, type: 'count', currency: null, text: '2' },
  },
  headline: 'total',
  query: {},
  link: { table: 'sales', filter: { all: [{ field: 'fld_sale_payment_status', op: 'in', value: ['unpaid'] }] } },
  chart: { kind: 'bar', type: 'money', currency: 'NGN', points: [{ label: 'Customer 1', value: '10000.00' }] },
  why: 'We add up the sales that are not fully paid.',
  updated_at: '2026-12-08T10:00:00Z',
}

function renderCard(role: Workspace['role'] = 'owner') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(insightKeys.list(workspace.id), [card])
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <WorkspaceContext.Provider value={{ workspace: { ...workspace, role }, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
          <InsightCard insight={card} />
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}

afterEach(() => vi.restoreAllMocks())

describe('Insight cards', () => {
  it('shows the sentence, the key number, the records and why', async () => {
    renderCard()
    expect(screen.getByText('₦15,000')).toBeInTheDocument()
    expect(screen.getByText(card.sentence)).toBeInTheDocument()
    const records = screen.getByRole('link', { name: /see the records/i })
    expect(decodeURIComponent(records.getAttribute('href')!)).toBe(
      '/w/ades-provisions/tables/sales?filter={"all":[{"field":"fld_sale_payment_status","op":"in","value":["unpaid"]}]}',
    )
    expect(screen.queryByText(card.why)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /why am i seeing this/i }))
    expect(screen.getByText(card.why)).toBeInTheDocument()
  })

  it('dismisses and snoozes through the API', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(card), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    const client = renderCard()
    await userEvent.selectOptions(screen.getByRole('combobox'), '7')
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const [path, init] = fetch.mock.calls[0]
    expect(path).toBe(`/api/workspaces/${workspace.id}/insights/i-1/snooze/`)
    expect(JSON.parse(String(init?.body))).toEqual({ days: 7 })
    await waitFor(() => expect(client.getQueryData(insightKeys.list(workspace.id))).toEqual([]))
    await userEvent.click(screen.getByRole('button', { name: /dismiss/i }))
    await waitFor(() => expect(fetch.mock.calls[1][0]).toBe(`/api/workspaces/${workspace.id}/insights/i-1/dismiss/`))
  })

  it("lets a viewer read cards but not hide them for everyone", () => {
    renderCard('viewer')
    expect(screen.queryByRole('button', { name: /dismiss/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
  })
})

describe('KPI row', () => {
  it('shows each number with its change and links to the records', () => {
    const kpis: Kpi[] = [
      {
        key: 'revenue',
        label: 'Sales this month',
        value: { value: '28000.00', type: 'money', currency: 'NGN', text: '₦28,000' },
        previous: { value: '8000.00', type: 'money', currency: 'NGN', text: '₦8,000' },
        change: '250.0',
        compared_with: 'the same days last month',
        link: { table: 'sales', ordering: 'fld_sale_date' },
      },
      {
        key: 'owed',
        label: 'Owed to you',
        value: { value: '15000.00', type: 'money', currency: 'NGN', text: '₦15,000' },
        previous: null,
        change: null,
        compared_with: null,
        link: null,
      },
    ]
    render(
      <MemoryRouter>
        <KpiRow kpis={kpis} base="/w/ades-provisions" />
      </MemoryRouter>,
    )
    expect(screen.getByText('Up 250%')).toBeInTheDocument()
    expect(screen.getByText(/the same days last month \(₦8,000\)/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /sales this month/i })).toHaveAttribute(
      'href',
      '/w/ades-provisions/tables/sales?ordering=fld_sale_date',
    )
    expect(screen.getByText('₦15,000')).toBeInTheDocument()
  })

  it('builds table links', () => {
    expect(linkPath('/w/x', { table: 'products' })).toBe('/w/x/tables/products')
  })
})
