import { describe, expect, it } from 'vitest'

import { PRODUCTS, SALES, table } from '@/test/retail'

import { formatDate, formatMoney, formatPercent, formatValue, shiftDecimal } from './format'
import type { FieldDef } from './ssd'

describe('format', () => {
  it('formats money from the string, in naira', () => {
    expect(formatMoney('1200000.00')).toBe('₦1,200,000.00')
    // Beyond float precision: still exact.
    expect(formatMoney('12345678901234567.89')).toBe('₦12,345,678,901,234,567.89')
  })

  it('shows dates day-first without a timezone shift', () => {
    expect(formatDate('2026-11-24')).toBe('24 Nov 2026')
    expect(formatDate('2026-01-01')).toBe('1 Jan 2026')
  })

  it('formats enum labels and empty values', () => {
    const status = table(SALES).fields.find((f) => f.id === 'fld_sale_payment_status')!
    expect(formatValue(status, 'part_paid')).toBe('Part paid')
    const price = table(PRODUCTS).fields.find((f) => f.id === 'fld_product_unit_price')!
    expect(formatValue(price, null)).toBe('')
  })
})

describe('percent fields (stored as fractions)', () => {
  it('moves the decimal point in the string', () => {
    expect(shiftDecimal('0.0133', 2)).toBe('1.33')
    expect(shiftDecimal('1.33', -2)).toBe('0.0133')
    expect(shiftDecimal('-0.5', 2)).toBe('-50')
    expect(shiftDecimal('15', -2)).toBe('0.15')
    expect(shiftDecimal('0', 2)).toBe('0')
  })

  it('shows 0.0133 as 1.33%', () => {
    expect(formatPercent('0.0133', 4)).toBe('1.33%')
    expect(formatPercent('0.6901', 4)).toBe('69.01%')
    expect(formatPercent('-0.0500', 4)).toBe('-5.00%')
  })

  it('formats a percent field as a percent', () => {
    const field = { id: 'f', key: 'f', label: 'Defect rate', type: 'decimal', scale: 4, display_format: 'percent' } as FieldDef
    expect(formatValue(field, '0.0133')).toBe('1.33%')
  })
})
