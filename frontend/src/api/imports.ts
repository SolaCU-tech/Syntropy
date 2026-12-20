/**
 * Imports after setup (spec section 15): add more spreadsheets and bring their rows into your
 * tables. Like setup, these screens always need a connection.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { postFile, POLL_MS, type Decision } from './setup'

export type ImportSummary = Schemas['ImportSummary']
export type ImportDetail = Schemas['ImportDetail']
export type ImportList = Schemas['ImportList']
export type ImportItem = Schemas['ImportItem']
export type ImportUpdate = Schemas['PatchedImportUpdateRequest']

export const importPaths = {
  list: (ws: string) => `/api/workspaces/${ws}/imports/`,
  one: (ws: string, id: string) => `/api/workspaces/${ws}/imports/${id}/`,
  decide: (ws: string, id: string) => `/api/workspaces/${ws}/imports/${id}/decisions/`,
  run: (ws: string, id: string) => `/api/workspaces/${ws}/imports/${id}/run/`,
}

export const importKeys = {
  list: (ws: string) => ['imports', ws] as const,
  one: (ws: string, id: string) => ['import', ws, id] as const,
}

export function isRunning(imp: { status: string } | undefined): boolean {
  return !!imp && (imp.status === 'queued' || imp.status === 'running')
}

export function useImports(ws: string) {
  return useQuery({
    queryKey: importKeys.list(ws),
    queryFn: () => api<ImportList>(importPaths.list(ws)),
    enabled: !!ws,
    refetchInterval: (q) => (q.state.data?.imports.some(isRunning) ? POLL_MS : false),
  })
}

export function useImport(ws: string, id: string) {
  const client = useQueryClient()
  return useQuery({
    queryKey: importKeys.one(ws, id),
    queryFn: async () => {
      const before = client.getQueryData<ImportDetail>(importKeys.one(ws, id))
      const imp = await api<ImportDetail>(importPaths.one(ws, id))
      if (before && isRunning(before) && imp.status === 'done') {
        // New records: tables, lookups, reports and insights read them afresh.
        void client.invalidateQueries({ predicate: (q) => q.queryKey[1] === ws && q.queryKey[0] !== 'import' })
        void client.invalidateQueries({ queryKey: importKeys.list(ws) })
      }
      return imp
    },
    refetchInterval: (q) => (isRunning(q.state.data) ? POLL_MS : false),
    enabled: !!ws && !!id,
  })
}

function useSetImport(ws: string) {
  const client = useQueryClient()
  return (imp: ImportDetail) => {
    client.setQueryData(importKeys.one(ws, imp.id), imp)
    void client.invalidateQueries({ queryKey: importKeys.list(ws) })
  }
}

export function useAddImportFile(ws: string) {
  const set = useSetImport(ws)
  return useMutation({
    mutationFn: (file: File) => postFile<ImportDetail>(importPaths.list(ws), file),
    onSuccess: set,
  })
}

export function useUpdateImport(ws: string, id: string) {
  const set = useSetImport(ws)
  return useMutation({
    mutationFn: (body: ImportUpdate) => api<ImportDetail>(importPaths.one(ws, id), { method: 'PATCH', body }),
    onSuccess: set,
  })
}

export function useDecideImport(ws: string, id: string) {
  const set = useSetImport(ws)
  return useMutation({
    mutationFn: (decisions: Decision[]) => api<ImportDetail>(importPaths.decide(ws, id), { method: 'POST', body: { decisions } }),
    onSuccess: set,
  })
}

export function useRunImport(ws: string, id: string) {
  const set = useSetImport(ws)
  return useMutation({
    mutationFn: () => api<ImportDetail>(importPaths.run(ws, id), { method: 'POST' }),
    onSuccess: set,
  })
}

export function useDiscardImport(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(importPaths.one(ws, id), { method: 'DELETE' }),
    onSuccess: () => client.invalidateQueries({ queryKey: importKeys.list(ws) }),
  })
}
