import type { QueryColumn, QueryResult } from '@/api/reports'
import { retailSSD } from '@/test/retail'

import { chartFor, drillDown, emptyGroups, formatAxis, formatBucket, formatCell, percentChange } from './result'

const col = (over: Partial<QueryColumn>): QueryColumn => ({
  key: 'm0',
  label: 'Total',
  role: 'measure',
  type: 'money',
  field_id: null,
  table_id: null,
  currency: 'NGN',
  scale: 2,
  bucket: null,
  agg: 'sum',
  ...over,
})

const byMonth: QueryResult = {
  columns: [col({ key: 'g0', role: 'dimension', type: 'period', bucket: 'month', field_id: 'fld_sale_date' }), col({})],
  rows: [{ g0: '2026-03-01', m0: '1500.00' }],
  truncated: false,
  query: {},
}

describe('result helpers', () => {
  it('finds grouping columns that are empty on every row', () => {
    const dim = col({ key: 'g0', label: 'Customer', role: 'dimension', type: 'text' })
    const blank: QueryResult = { ...byMonth, columns: [dim, col({})], rows: [{ g0: null, m0: '1' }, { g0: '', m0: '2' }] }
    expect(emptyGroups(blank).map((c) => c.label)).toEqual(['Customer'])
    expect(emptyGroups({ ...blank, rows: [{ g0: null, m0: '1' }, { g0: 'Ada', m0: '2' }] })).toEqual([])
    expect(emptyGroups(byMonth)).toEqual([])
  })

  it('formats buckets, money and references', () => {
    expect(formatBucket('2026-03-01', 'month')).toBe('Mar 2026')
    expect(formatBucket('2026-04-01', 'quarter')).toBe('Q2 2026')
    expect(formatCell(col({}), '1500.00')).toMatch(/1,500\.00/)
    expect(formatCell(col({ type: 'reference', role: 'dimension' }), { id: 'c1', title: 'Mama Nkechi' })).toBe('Mama Nkechi')
    expect(formatCell(col({ type: 'reference', role: 'dimension' }), null)).toBe('(none)')
    expect(formatAxis(col({}), 1_200_000)).toBe('₦1.2M')
  })

  it('picks a chart that suits the data', () => {
    expect(chartFor(byMonth)).toBe('line')
    expect(chartFor({ ...byMonth, columns: [col({ key: 'g0', role: 'dimension', type: 'reference' }), col({})] })).toBe('bar')
    expect(chartFor({ ...byMonth, columns: [col({})] })).toBe('number')
    expect(chartFor({ ...byMonth, columns: [col({ key: 's0', role: 'field', type: 'text' })] })).toBe('table')
    expect(chartFor(byMonth, 'table')).toBe('table')
  })

  it('works out the change from the previous period', () => {
    expect(percentChange('150', '100')).toBe(50)
    expect(percentChange('50', '100')).toBe(-50)
    expect(percentChange('50', '0')).toBeNull()
  })

  it('turns a grouped row into the table filter behind it', () => {
    const ast = {
      table: 'tbl_sales',
      where: { all: [{ field: 'fld_sale_payment_status', op: 'in', value: ['unpaid', 'partial'] }] },
      group_by: [{ field: 'fld_sale_customer' }],
    }
    const result: QueryResult = {
      columns: [col({ key: 'g0', role: 'dimension', type: 'reference', field_id: 'fld_sale_customer' }), col({})],
      rows: [{ g0: { id: 'c1', title: 'A' }, m0: '10' }],
      truncated: false,
      query: ast,
    }
    const drill = drillDown(retailSSD, ast, result, result.rows[0], {
      dateField: { field: 'fld_sale_date' },
      period: { name: 'this_month', start: '2026-12-01', end: '2026-12-31' },
    })
    expect(drill?.tableKey).toBe('sales')
    expect(JSON.parse(drill!.filter).all).toEqual([
      { field: 'fld_sale_payment_status', op: 'in', value: ['unpaid', 'partial'] },
      { field: 'fld_sale_date', op: 'gte', value: '2026-12-01' },
      { field: 'fld_sale_date', op: 'lt', value: '2027-01-01' },
      { field: 'fld_sale_customer', op: 'eq', value: 'c1' },
    ])
  })

  it('drills into a month bucket and refuses links it cannot express', () => {
    const ast = { table: 'tbl_sales', group_by: [{ field: 'fld_sale_date', bucket: 'month' }] }
    const drill = drillDown(retailSSD, ast, byMonth, byMonth.rows[0])
    expect(JSON.parse(drill!.filter).all).toEqual([
      { field: 'fld_sale_date', op: 'gte', value: '2026-03-01' },
      { field: 'fld_sale_date', op: 'lt', value: '2026-04-01' },
    ])
    const via = { table: 'tbl_sales', group_by: [{ field: 'fld_customer_area', via: ['fld_sale_customer'] }] }
    expect(drillDown(retailSSD, via, byMonth, { g0: 'Yaba' })).toBeNull()
  })
})
