import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { deleteUserDB, openUserDB } from '@/features/sync/db'
import { renderInWorkspace } from '@/test/render'
import { CUSTOMERS, PRODUCTS, retailSSD, SALES, table } from '@/test/retail'

import { valuesForEdit } from '@/lib/ssd'

import { RecordForm } from './RecordForm'

const RICE = '0190f5e2-0000-7000-8000-000000000001'
const ADA = '0190f5e2-0000-7000-8000-000000000002'

beforeEach(() => openUserDB('form-test'))
afterEach(async () => {
  vi.unstubAllGlobals()
  await deleteUserDB()
})

function renderSaleForm(onSubmit = vi.fn().mockResolvedValue(undefined)) {
  renderInWorkspace(<RecordForm ssd={retailSSD} table={table(SALES)} onSubmit={onSubmit} />, {
    lookups: {
      [PRODUCTS]: [{ id: RICE, title: 'Rice 50kg', version: 1 }],
      [CUSTOMERS]: [{ id: ADA, title: 'Adaeze Okafor', version: 1 }],
    },
  })
  return onSubmit
}

describe('RecordForm', () => {
  it('marks required fields and blocks an incomplete save', async () => {
    const onSubmit = renderSaleForm()
    expect(screen.getByLabelText(/Quantity/)).toHaveAttribute('aria-required', 'true')
    await userEvent.click(screen.getByRole('button', { name: /Save/ }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect((await screen.findAllByText('This field is required.')).length).toBeGreaterThan(0)
  })

  it('defaults the sale date to today and submits canonical values', async () => {
    const onSubmit = renderSaleForm()
    const user = userEvent.setup()
    expect((screen.getByLabelText(/^Date/) as HTMLInputElement).value).toMatch(/^\d{4}-\d{2}-\d{2}$/)

    await user.click(screen.getByRole('combobox', { name: /Product/ }))
    await user.click(screen.getByRole('option', { name: 'Rice 50kg' }))
    await user.type(screen.getByLabelText(/Quantity/), '2')
    await user.type(screen.getByLabelText(/Unit price/), '45000')
    await user.type(screen.getByLabelText(/^Total/), '90,000')
    await user.selectOptions(screen.getByLabelText(/^Payment/), 'unpaid')
    await user.click(screen.getByRole('button', { name: /Save/ }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      fld_sale_product: RICE,
      fld_sale_quantity: 2,
      fld_sale_unit_price: '45000.00',
      fld_sale_total_amount: '90000.00',
      fld_sale_amount_paid: '0.00',
      fld_sale_payment_status: 'unpaid',
      fld_sale_customer: null,
    })
  })

  it('never asks for In stock and starts the count at what is in stock now', async () => {
    const products = table(PRODUCTS)
    const stored = {
      fld_product_name: 'Rice 50kg',
      fld_product_category: 'provisions',
      fld_product_unit_price: '45000.00',
      fld_product_stock_quantity: 12,
      fld_product_in_stock: 9,
      fld_product_reorder_level: 5,
    }
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderInWorkspace(
      <RecordForm ssd={retailSSD} table={products} initial={valuesForEdit(products, stored)} onSubmit={onSubmit} />,
    )
    expect(screen.queryByLabelText(/^In stock/)).not.toBeInTheDocument()
    const count = screen.getByLabelText(/^Stock count/) as HTMLInputElement
    expect(count.value).toBe('9')
    expect(screen.getByText(/Change it after counting your stock/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Save/ }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('fld_product_in_stock')
    // Oversold stock shows as zero on the shelf, never below the count's minimum.
    expect(valuesForEdit(products, { ...stored, fld_product_in_stock: -3 }).fld_product_stock_quantity).toBe(0)
  })

  it('shows server errors on the right field', async () => {
    const onSubmit = vi.fn().mockResolvedValue({
      kind: 'invalid',
      recordId: 'x',
      message: 'Another record already has this value.',
      details: { fld_customer_phone: ['Another record already has this value.'] },
    })
    renderInWorkspace(<RecordForm ssd={retailSSD} table={table(CUSTOMERS)} onSubmit={onSubmit} />)
    const user = userEvent.setup()
    await user.type(screen.getByLabelText(/Name/), 'Ada')
    await user.type(screen.getByLabelText(/Phone/), '0803')
    await user.click(screen.getByRole('button', { name: /Save/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Another record already has this value.')
    expect(screen.getByLabelText(/Phone/)).toHaveAttribute('aria-invalid', 'true')
  })

  it('creates a linked customer inline while offline and picks it', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    renderSaleForm()
    const user = userEvent.setup()
    await user.click(screen.getByRole('combobox', { name: /Customer/ }))
    await user.click(screen.getByRole('option', { name: /New customer/ }))
    const inline = screen.getByRole('form', { name: 'Customer form' })
    await user.type(inline.querySelector('input')!, 'Bisi Market')
    await user.click(screen.getByRole('button', { name: 'Add customer' }))
    expect(await screen.findByTestId('picked-customer')).toHaveTextContent('Bisi Market')
  })
})

describe('a receipt with many items (ADR-31)', () => {
  const receipts = {
    id: 'tbl_receipts',
    key: 'receipts',
    label: 'Receipts',
    fields: [{ id: 'fld_receipt_no', key: 'receipt_no', label: 'Receipt no', type: 'text', required: true, unique: true, display_role: 'title' }],
  }
  const items = {
    id: 'tbl_items',
    key: 'receipt_items',
    label: 'Receipt items',
    fields: [
      { id: 'fld_item_receipt', key: 'receipt', label: 'Receipt', type: 'reference', required: true },
      { id: 'fld_item_what', key: 'what', label: 'What', type: 'text', required: true, display_role: 'title' },
      { id: 'fld_item_qty', key: 'qty', label: 'Qty', type: 'integer', required: true },
    ],
  }
  const ssd = {
    ...retailSSD,
    tables: [receipts, items],
    relationships: [
      { id: 'rel_items', from_table: 'tbl_items', from_field: 'fld_item_receipt', to_table: 'tbl_receipts', optional: false, on_delete: 'cascade', cardinality: 'many_to_one', description: 'Each item is on one receipt', lines: true },
    ],
  } as unknown as typeof retailSSD

  it('adds several items in one go and leaves out a blank one', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderInWorkspace(<RecordForm ssd={ssd} table={ssd.tables[0]} onSubmit={onSubmit} />)
    await user.type(screen.getByLabelText(/^Receipt no/), 'R-1')
    const first = screen.getByRole('group', { name: 'receipt item 1' })
    await user.type(within(first).getByLabelText(/^What/), 'Rice')
    await user.type(within(first).getByLabelText(/^Qty/), '2')
    await user.click(screen.getByRole('button', { name: /Add another receipt item/ }))
    const second = screen.getByRole('group', { name: 'receipt item 2' })
    await user.type(within(second).getByLabelText(/^What/), 'Beans')
    await user.type(within(second).getByLabelText(/^Qty/), '3')
    await user.click(screen.getByRole('button', { name: /Add another receipt item/ })) // left blank
    await user.click(screen.getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    const [values, lines] = onSubmit.mock.calls[0]
    expect(values).toMatchObject({ fld_receipt_no: 'R-1' })
    expect(lines).toHaveLength(1)
    expect(lines[0].rows).toEqual([
      { fld_item_what: 'Rice', fld_item_qty: 2 },
      { fld_item_what: 'Beans', fld_item_qty: 3 },
    ])
  })

  it('stops on an incomplete item', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderInWorkspace(<RecordForm ssd={ssd} table={ssd.tables[0]} onSubmit={onSubmit} />)
    await user.type(screen.getByLabelText(/^Receipt no/), 'R-2')
    await user.type(within(screen.getByRole('group', { name: 'receipt item 1' })).getByLabelText(/^What/), 'Rice')
    await user.click(screen.getByRole('button', { name: /^Save/ }))
    expect(await screen.findByText('Check the receipt items below.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })
})

describe('worked-out values (ADR-32)', () => {
  function ruledSSD() {
    const ssd = structuredClone(retailSSD)
    const sales = ssd.tables.find((t) => t.id === SALES)!
    for (const f of sales.fields) {
      if (f.id === 'fld_sale_unit_price')
        Object.assign(f, {
          description: 'The price of the product',
          rule: { kind: 'fill', expr: { field: 'fld_product_unit_price', via: 'fld_sale_product' }, origin: 'formula' },
        })
      if (f.id === 'fld_sale_total_amount')
        Object.assign(f, {
          required: false,
          rule: { kind: 'formula', expr: { op: '*', args: [{ field: 'fld_sale_quantity' }, { field: 'fld_sale_unit_price' }] }, origin: 'formula' },
        })
    }
    return ssd
  }

  it('fills the price in from the product and shows the total as it is typed', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ values: { fld_sale_unit_price: '45000.00', fld_sale_total_amount: '90000.00' } }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const ssd = ruledSSD()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderInWorkspace(<RecordForm ssd={ssd} table={ssd.tables.find((t) => t.id === SALES)!} onSubmit={onSubmit} />, {
      lookups: { [PRODUCTS]: [{ id: RICE, title: 'Rice 50kg', version: 1 }], [CUSTOMERS]: [] },
    })
    const user = userEvent.setup()
    expect(screen.queryByLabelText(/^Total/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('combobox', { name: /Product/ }))
    await user.click(screen.getByRole('option', { name: 'Rice 50kg' }))
    await user.type(screen.getByLabelText(/Quantity/), '2')

    await waitFor(() => expect(screen.getByLabelText(/Unit price/)).toHaveValue('45000.00'))
    expect(screen.getByText(/Filled in for you; you can change it/)).toBeInTheDocument()
    const worked = screen.getByLabelText('Worked out')
    expect(within(worked).getByText(/^Total/)).toBeInTheDocument()
    const call = fetchMock.mock.calls.at(-1)!
    expect(String(call[0])).toMatch(/records\/preview\/$/)

    await user.selectOptions(screen.getByLabelText(/^Payment/), 'unpaid')
    await user.click(screen.getByRole('button', { name: /Save/ }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    // The filled-in price is left for the server to work out; the total is never sent.
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('fld_sale_unit_price')
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty('fld_sale_total_amount')
  })
})
