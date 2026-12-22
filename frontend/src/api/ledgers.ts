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
}

export const ledgerKeys = {
  list: (ws: string) => ['ledgers', ws] as const,
  one: (ws: string, id: string) => ['ledger', ws, id] as const,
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
    mutationFn: ({ file, table }: { file: File; table?: string }) =>
      postFile<LedgerPageDetail>(ledgerPaths.list(ws), file, 'image', table ? { table } : {}),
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
