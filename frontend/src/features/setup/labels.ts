import type { Workspace } from '@/api/client'
import type { BusinessProfile, ReviewItem } from '@/api/setup'

export const BUSINESS_TYPES: { value: NonNullable<BusinessProfile['business_type']>; label: string }[] = [
  { value: 'retail_shop', label: 'Retail shop' },
  { value: 'restaurant', label: 'Restaurant' },
  { value: 'pharmacy', label: 'Pharmacy' },
  { value: 'fashion', label: 'Fashion' },
  { value: 'wholesale', label: 'Wholesale' },
  { value: 'services', label: 'Services' },
  { value: 'other', label: 'Other' },
]

export const SIZES = [
  { value: 'just_me', label: 'Just me' },
  { value: '2_5', label: '2 to 5' },
  { value: '6_20', label: '6 to 20' },
  { value: '20_plus', label: 'More than 20' },
] as const

export const CURRENCIES = [
  { value: 'NGN', label: '₦ Naira (NGN)' },
  { value: 'GHS', label: '₵ Cedi (GHS)' },
  { value: 'KES', label: 'KSh Shilling (KES)' },
  { value: 'USD', label: '$ US dollar (USD)' },
  { value: 'GBP', label: '£ Pound (GBP)' },
]

export const QUICK_FACTS = [
  'I sell on credit',
  'I track stock',
  'I pay suppliers',
  'I track expenses',
  'Customers pay in instalments',
  'I sell online',
  'I have more than one branch',
  'I take orders in advance',
]

export const DESCRIBE_PROMPTS = [
  'What do you sell?',
  'Who buys from you?',
  'Do customers pay later?',
  'Do you track stock or expenses?',
  'Do you have suppliers?',
]

/** The four onboarding steps after the account exists (spec section 16, steps 2 to 5). */
export const STEPS = ['business', 'describe', 'records', 'review'] as const
export const STEP_LABELS: Record<(typeof STEPS)[number], string> = {
  business: 'Your business',
  describe: 'Describe it',
  records: 'Your records',
  review: 'Review and start',
}

const CHOICES: Record<string, string> = {
  value: 'Type the right value',
  empty: 'Leave it empty',
  skip_row: 'Skip this row',
  use_suggestion: 'Yes, use it',
  use_option: 'Pick a choice',
  add_record: 'Add it as new',
  merge: 'Same, merge them',
  keep: 'Keep them separate',
  accept: 'Accept',
  undo: 'Undo',
  day_first: 'Day first',
  month_first: 'Month first',
  keep_first: 'Keep one per value (leave the repeats out)',
  allow_repeats: 'Allow repeats',
  add_record_number: 'Keep them all and give each its own number',
  apply_rule: 'Use the rule',
  keep_typed: 'Keep it typed in',
  use_worked_out: "Use Syntropy's rule",
}

/** A plain-language button label for a choice; dates show how the first example reads. */
export function choiceLabel(choice: string, item?: ReviewItem): string {
  if ((choice === 'day_first' || choice === 'month_first') && item) {
    const readings = item.payload.readings as Record<string, string | null> | undefined
    const example = (item.payload.examples as string[] | undefined)?.[0]
    const reading = readings?.[choice]
    if (example && reading) return `${CHOICES[choice]}: ${example} is ${readableDate(reading)}`
  }
  if (choice === 'undo' && item?.kind === 'worked_out') return 'Type it in instead'
  return CHOICES[choice] ?? choice.replace(/_/g, ' ')
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

function readableDate(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  return y && m && d ? `${d} ${MONTHS[m - 1]} ${y}` : iso
}

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function plural(n: number, word: string, many = `${word}s`): string {
  return `${n.toLocaleString('en-NG')} ${n === 1 ? word : many}`
}

/** Only the owner or an admin sets up, reviews and activates a workspace. */
export function canSetUp(role: Workspace['role'] | undefined) {
  return role === 'owner' || role === 'admin'
}
