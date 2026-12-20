import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import type { AskResponse } from '@/api/ask'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'
import { retailSSD } from '@/test/retail'

import { AskPage } from './AskPage'
import { chips, fieldChoices, type Ast } from './query'

const base = `/api/workspaces/${workspace.id}`

const ast: Ast = {
  table: 'tbl_sales',
  where: {
    all: [
      { field: 'fld_sale_date', op: 'in_period', value: 'this_month' },
      { field: 'fld_customer_area', via: ['fld_sale_customer'], op: 'eq', value: 'Yaba' },
    ],
  },
  group_by: [{ field: 'fld_sale_product' }],
  measures: [{ agg: 'sum', field: 'fld_sale_total_amount' }],
  order_by: [{ by: 'm0', dir: 'desc' }],
  limit: 10,
}

const money = { field_id: 'fld_sale_total_amount', table_id: 'tbl_sales', currency: 'NGN', scale: 2, bucket: null, agg: 'sum' }
const answer: AskResponse = {
  outcome: 'answer',
  question: 'Which products sold best this month in Yaba?',
  interpretation: 'Total sale amount by product this month, for customers in Yaba.',
  title: 'Best products in Yaba',
  chart: 'bar',
  query: ast,
  result: {
    columns: [
      { key: 'g0', label: 'Product', role: 'dimension', type: 'reference', field_id: 'fld_sale_product', table_id: 'tbl_products', currency: null, scale: null, bucket: null, agg: null },
      { key: 'm0', label: 'Total amount', role: 'measure', type: 'money', ...money },
    ],
    rows: [{ g0: { id: 'p1', title: 'Rice 50kg bag' }, m0: '130000.00' }],
    truncated: false,
    query: ast,
  },
  clarify_question: null,
  options: [],
  message: null,
}

function mockApi(routes: Record<string, (init?: RequestInit) => unknown>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: key }), { status: 404 })
    return new Response(JSON.stringify(route(init)), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderAsk(path = '/w/ades-provisions/ask') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceContext.Provider value={{ workspace, ssd: retailSSD, schemaVersion: 1, offline: false, tables: retailSSD.tables }}>
          <Routes>
            <Route path="/w/:slug/ask" element={<AskPage />} />
          </Routes>
        </WorkspaceContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('the interpretation strip', () => {
  it('reads the query in owner language', () => {
    expect(chips(retailSSD, ast).map((c) => c.label)).toEqual([
      'Sales',
      'Total',
      'Date: this month',
      'Customer area is Yaba',
      'By product',
      'Top 10',
    ])
  })

  it('removes a grouping and renumbers the sort', () => {
    const two: Ast = { ...ast, group_by: [{ field: 'fld_sale_date', bucket: 'month' }, { field: 'fld_sale_product' }], order_by: [{ by: 'g1', dir: 'asc' }] }
    const byMonth = chips(retailSSD, two).find((c) => c.label === 'By date (month)')!
    expect(byMonth.remove!()).toMatchObject({ group_by: [{ field: 'fld_sale_product' }], order_by: [{ by: 'g0', dir: 'asc' }] })
  })

  it('reads related-record conditions and columns, and removes a column with its sort', () => {
    const related: Ast = {
      table: 'tbl_customers',
      where: {
        all: [
          { related: { table: 'tbl_sales', link: 'fld_sale_customer' }, has: 'none' },
          { related: { table: 'tbl_sales', link: 'fld_sale_customer' }, has: 'gt', value: 3 },
          { related: { table: 'tbl_sales', link: 'fld_sale_customer' }, has: 'gte', agg: 'sum', field: 'fld_sale_total_amount', value: 50000 },
        ],
      },
      select: [{ field: 'fld_customer_name' }],
      related: [{ related: { table: 'tbl_sales', link: 'fld_sale_customer' } }],
      order_by: [{ by: 'r0', dir: 'desc' }],
    }
    const out = chips(retailSSD, related)
    expect(out.map((c) => c.label)).toEqual([
      'Customers',
      'No sales',
      'More than 3 sales',
      'Total sales at least 50,000',
      'Show name',
      'Show number of sales',
      'Highest first',
    ])
    expect(out.find((c) => c.key === 'r0')!.remove!()).toEqual({ ...related, related: undefined, order_by: [] })
  })

  it('offers fields one link away in the builder', () => {
    const labels = fieldChoices(retailSSD, retailSSD.tables.find((t) => t.id === 'tbl_sales')!).map((c) => c.label)
    expect(labels).toContain('Customer area')
    expect(labels).toContain('Product category')
  })
})

describe('Ask', () => {
  it('asks, shows what was computed, reruns an edit without AI and saves a report', async () => {
    const fetch = mockApi({
      [`GET ${base}/ask/examples/`]: () => ({ examples: ['Who owes me the most?'] }),
      [`POST ${base}/ask/`]: () => answer,
      [`POST ${base}/query/`]: () => ({ ...answer.result, rows: [] }),
      [`POST ${base}/reports/`]: (init) => ({ id: 'r-9', ...JSON.parse(String(init?.body)) }),
    })
    renderAsk()
    await userEvent.click(await screen.findByRole('button', { name: 'Who owes me the most?' }))
    expect(await screen.findByText(answer.interpretation)).toBeInTheDocument()
    expect(screen.getByText('Customer area is Yaba')).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'Rice 50kg bag' })).toBeInTheDocument() // no link: a filter through a link can't be a table filter

    await userEvent.click(screen.getByRole('button', { name: 'Remove Customer area is Yaba' }))
    await waitFor(() => expect(fetch.mock.calls.some(([p]) => String(p).endsWith('/query/'))).toBe(true))
    const sent = JSON.parse(String(fetch.mock.calls.find(([p]) => String(p).endsWith('/query/'))![1]!.body))
    expect(sent.query.where.all).toEqual([{ field: 'fld_sale_date', op: 'in_period', value: 'this_month' }])
    expect(await screen.findByText('No records in this period.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /pin to home/i }))
    expect(await screen.findByText(/saved and pinned to home/i)).toBeInTheDocument()
    const report = JSON.parse(String(fetch.mock.calls.find(([p]) => String(p).endsWith('/reports/'))![1]!.body))
    expect(report).toMatchObject({ title: 'Best products in Yaba', pinned: true, chart: 'bar' })
    expect(report.query.where.all).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: /show the query/i }))
    expect(screen.getByText(/"in_period"/)).toBeInTheDocument()
  })

  it('says when it answers with something other than what was asked', async () => {
    const note = "Your records have gross profit, not net profit: expenses aren't tracked."
    mockApi({
      [`GET ${base}/ask/examples/`]: () => ({ examples: ['Who owes me the most?'] }),
      [`POST ${base}/ask/`]: () => ({ ...answer, substitution: note }),
    })
    renderAsk()
    await userEvent.click(await screen.findByRole('button', { name: 'Who owes me the most?' }))
    expect(await screen.findByRole('note')).toHaveTextContent(note)
  })

  it('flags an answer where every record falls under (none)', async () => {
    const blank = { ...answer, result: { ...answer.result!, rows: [{ g0: null, m0: '130000.00' }] } }
    mockApi({
      [`GET ${base}/ask/examples/`]: () => ({ examples: ['Who owes me the most?'] }),
      [`POST ${base}/ask/`]: () => blank,
    })
    renderAsk()
    await userEvent.click(await screen.findByRole('button', { name: 'Who owes me the most?' }))
    expect(await screen.findByRole('note')).toHaveTextContent('"Product" is empty in your records')
  })

  it('offers a choice when the question is ambiguous, and is honest when it cannot answer', async () => {
    let call = 0
    mockApi({
      [`GET ${base}/ask/examples/`]: () => ({ examples: [] }),
      [`POST ${base}/ask/`]: () =>
        ++call === 1
          ? { ...answer, outcome: 'clarify', query: null, result: null, clarify_question: 'Money or number of sales?', options: ['Total sale amount', 'Number of sales'] }
          : { ...answer, outcome: 'cannot_answer', query: null, result: null, message: "You don't track expenses yet, so this can't be answered from your records." },
    })
    renderAsk('/w/ades-provisions/ask?q=How%20are%20sales&go=1')
    expect(await screen.findByText('Money or number of sales?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Number of sales' }))
    expect(await screen.findByText(/you don't track expenses yet/i)).toBeInTheDocument()
  })
})
