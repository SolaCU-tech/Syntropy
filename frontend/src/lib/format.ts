import type { FieldDef } from './ssd'

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const WORKSPACE_TIMEZONE = 'Africa/Lagos'

const moneyFormats = new Map<string, Intl.NumberFormat>()

/**
 * Money arrives as a decimal string and is formatted from the string, never through a JS
 * float (ADR-25). Intl.NumberFormat formats numeric strings exactly.
 */
export function formatMoney(value: string, currency = 'NGN'): string {
  let format = moneyFormats.get(currency)
  if (!format) {
    format = new Intl.NumberFormat('en-NG', { style: 'currency', currency })
    moneyFormats.set(currency, format)
  }
  return format.format(value as unknown as number)
}

export function formatDecimal(value: string, scale: number | null): string {
  return new Intl.NumberFormat('en-NG', {
    minimumFractionDigits: scale ?? 0,
    maximumFractionDigits: scale ?? 0,
  }).format(value as unknown as number)
}

/**
 * A percent kept as a fraction: "0.0133" -> "1.33%". The decimal point moves in the string,
 * never through a float (ADR-25); a fraction at scale 4 shows 2 decimals of a percent.
 */
/** Move a decimal string's point by ``places`` (2: "0.0133" -> "1.33"), without floats. */
export function shiftDecimal(value: string, places: number): string {
  const text = value.trim()
  const sign = text.startsWith('-') ? '-' : ''
  const [whole = '0', frac = ''] = text.replace(/^[-+]/, '').split('.')
  let digits = whole + frac
  let point = whole.length + places
  if (point < 0) {
    digits = '0'.repeat(-point) + digits
    point = 0
  }
  digits = digits.padEnd(point, '0')
  const intPart = digits.slice(0, point).replace(/^0+(?=\d)/, '') || '0'
  const fracPart = digits.slice(point).replace(/0+$/, '')
  const out = fracPart ? `${intPart}.${fracPart}` : intPart
  return out === '0' ? '0' : `${sign}${out}`
}

export function formatPercent(value: string, scale: number | null): string {
  return `${formatDecimal(shiftDecimal(value, 2), Math.max(0, (scale ?? 2) - 2))}%`
}

/** "2026-11-24" -> "24 Nov 2026", without any timezone shift. */
export function formatDate(value: string): string {
  const [y, m, d] = value.split('-').map(Number)
  if (!y || !m || !d) return value
  return `${d} ${MONTHS[m - 1]} ${y}`
}

/** An ISO datetime shown day-first in the workspace timezone. */
export function formatDateTime(value: string, timeZone = WORKSPACE_TIMEZONE): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone,
  }).format(date)
}

export function todayISO(timeZone = WORKSPACE_TIMEZONE): string {
  // en-CA formats as YYYY-MM-DD.
  return new Intl.DateTimeFormat('en-CA', { timeZone }).format(new Date())
}

/** Plain text for a field value; links are resolved by the caller. */
export function formatValue(field: FieldDef, value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  switch (field.type) {
    case 'decimal':
      if (field.currency) return formatMoney(String(value), field.currency)
      if (field.display_format === 'percent') return formatPercent(String(value), field.scale)
      return formatDecimal(String(value), field.scale)
    case 'integer':
      return new Intl.NumberFormat('en-NG').format(Number(value))
    case 'date':
      return formatDate(String(value))
    case 'datetime':
      return formatDateTime(String(value))
    case 'boolean':
      return value ? 'Yes' : 'No'
    case 'enum':
      return field.options?.find((o) => o.key === value)?.label ?? String(value)
    default:
      return String(value)
  }
}

export function isNumeric(field: FieldDef): boolean {
  return field.type === 'integer' || field.type === 'decimal'
}
