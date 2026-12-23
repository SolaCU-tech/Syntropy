/**
 * Handwritten ledger pages (Phase 7, docs/ledgers.md): add a photo, check what was read,
 * then send the rows to an import. A page added during setup, before there are tables,
 * becomes one of the setup's files instead. These screens need a connection.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { importKeys } from './imports'
import { POLL_MS, postFile, setupKeys } from './setup'

export type LedgerPageInfo = Schemas['LedgerPage']

export type LedgerFlag =
  | 'illegible'
  | 'unsure'
  | 'check'
  | 'not_a_number'
  | 'readings_differ'
  | 'total_differs'
  | 'total_incomplete'

export interface LedgerCell {
  text: string
  value: string | null
  sure: number
  box: [number, number, number, number] | null
  flags: LedgerFlag[]
  notes: string[]
  second?: string | null
  checked?: boolean
  edited?: boolean
}

export interface LedgerRow {
  cells: Record<string, LedgerCell>
  flags: ('second_missed' | 'only_second')[]
  checked?: boolean
  added?: boolean
}

export interface LedgerColumn {
  key: string
  heading: string
  field: string | null
  kind: 'number' | 'date' | 'choice' | 'link' | 'yes_no' | 'text'
}

export interface LedgerTotal {
  column: string
  label: string
  text: string
  written: string | null
  sum: string
  status: 'matches' | 'differs' | 'incomplete' | 'unreadable'
  box: [number, number, number, number] | null
}

export interface LedgerReading {
  table: string | null
  columns: LedgerColumn[]
  rows: LedgerRow[]
  totals: LedgerTotal[]
  notes: string
  second_reading: boolean
  readings_differ: number | null
  flagged: number
}

export type LedgerPageDetail = Omit<LedgerPageInfo, 'reading'> & { reading: LedgerReading | null }

export interface LedgerEdit {
  cells?: { row: number; column: string; value: string | null }[]
  remove_rows?: number[]
  add_row?: boolean
  table?: string
  columns?: Record<string, string>
}

const base = (ws: string) => `/api/workspaces/${ws}/ledgers/`

export const ledgerPaths = {
  list: base,
  one: (ws: string, id: string) => `${base(ws)}${id}/`,
  image: (ws: string, id: string) => `${base(ws)}${id}/image/`,
  import: (ws: string, id: string) => `${base(ws)}${id}/import/`,
  batch: (ws: string, batch: string) => `${base(ws)}batches/${batch}/`,
  continue: (ws: string, batch: string) => `${base(ws)}batches/${batch}/continue/`,
}

export const ledgerKeys = {
  list: (ws: string) => ['ledgers', ws] as const,
  one: (ws: string, id: string) => ['ledger', ws, id] as const,
  batch: (ws: string, batch: string) => ['ledger-batch', ws, batch] as const,
}

export function useLedgers(ws: string) {
  return useQuery({
    queryKey: ledgerKeys.list(ws),
    queryFn: () => api<LedgerPageInfo[]>(ledgerPaths.list(ws)),
    enabled: !!ws,
    refetchInterval: (q) => (q.state.data?.some((p) => p.status === 'reading') ? POLL_MS : false),
  })
}

export function useLedger(ws: string, id: string) {
  return useQuery({
    queryKey: ledgerKeys.one(ws, id),
    queryFn: () => api<LedgerPageDetail>(ledgerPaths.one(ws, id)),
    refetchInterval: (q) => (q.state.data?.status === 'reading' ? POLL_MS : false),
  })
}

export function useAddLedger(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ file, table, batch }: { file: File; table?: string; batch?: string }) =>
      postFile<LedgerPageDetail>(ledgerPaths.list(ws), file, 'image', { ...(table ? { table } : {}), ...(batch ? { batch } : {}) }),
    onSuccess: (page) => {
      client.setQueryData(ledgerKeys.one(ws, page.id), page)
      void client.invalidateQueries({ queryKey: ledgerKeys.list(ws) })
    },
  })
}

export function useEditLedger(ws: string, id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (edit: LedgerEdit) => api<LedgerPageDetail>(ledgerPaths.one(ws, id), { method: 'PATCH', body: edit }),
    onSuccess: (page) => client.setQueryData(ledgerKeys.one(ws, id), page),
  })
}

export function useImportLedger(ws: string, id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<LedgerPageDetail>(ledgerPaths.import(ws, id), { method: 'POST' }),
    onSuccess: (page) => {
      client.setQueryData(ledgerKeys.one(ws, id), page)
      void client.invalidateQueries({ queryKey: ledgerKeys.list(ws) })
      void client.invalidateQueries({ queryKey: importKeys.list(ws) })
      void client.invalidateQueries({ queryKey: setupKeys.files(ws) })
    },
  })
}

export function useDeleteLedger(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<undefined>(ledgerPaths.one(ws, id), { method: 'DELETE' }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ledgerKeys.list(ws) }),
  })
}

// --- Batches: photos added together, reviewed together (the photo review) ---------------

export type LedgerBatch = Schemas['Batch']
export type LedgerBatchItem = Schemas['BatchItem']

export interface BatchEdit {
  cells?: { page: string; row: number; column: string; value: string | null }[]
  keep_rows?: { page: string; row: number }[]
  remove_rows?: { page: string; row: number }[]
  table?: string
  columns?: Record<string, string>
}

/** A batch id. crypto.randomUUID is missing on plain-http pages (a phone on the local network). */
export function newBatchId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  const hex = Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16))
  hex[12] = '4'
  hex[16] = ((parseInt(hex[16], 16) & 3) | 8).toString(16)
  const h = hex.join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

export function useLedgerBatch(ws: string, batch: string) {
  return useQuery({
    queryKey: ledgerKeys.batch(ws, batch),
    queryFn: () => api<LedgerBatch>(ledgerPaths.batch(ws, batch)),
    refetchInterval: (q) => ((q.state.data?.reading ?? 0) > 0 ? POLL_MS : false),
  })
}

export function useEditBatch(ws: string, batch: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (edit: BatchEdit) => api<LedgerBatch>(ledgerPaths.batch(ws, batch), { method: 'PATCH', body: edit }),
    onSuccess: (data) => client.setQueryData(ledgerKeys.batch(ws, batch), data),
  })
}

export function useContinueBatch(ws: string, batch: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<LedgerBatch>(ledgerPaths.continue(ws, batch), { method: 'POST' }),
    onSuccess: (data) => {
      client.setQueryData(ledgerKeys.batch(ws, batch), data)
      void client.invalidateQueries({ queryKey: ledgerKeys.list(ws) })
      void client.invalidateQueries({ queryKey: importKeys.list(ws) })
      void client.invalidateQueries({ queryKey: setupKeys.files(ws) })
    },
  })
}

const FLAG_TEXT: Record<string, string> = {
  illegible: "Couldn't be read",
  unsure: 'The AI wasn’t sure',
  check: 'Doesn’t match what’s written',
  not_a_number: 'Not a number',
  readings_differ: 'The two readings differ',
  total_differs: 'The column doesn’t add up to the written total',
  total_incomplete: 'The total can’t be checked until every cell is read',
  second_missed: 'Only one reading saw this row',
  only_second: 'Only one reading saw this row',
}

export function flagText(flag: string): string {
  return FLAG_TEXT[flag] ?? flag
}

export function needsCheck(cell: LedgerCell): boolean {
  return cell.flags.length > 0 && !cell.checked
}
