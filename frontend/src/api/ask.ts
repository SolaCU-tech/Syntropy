/** Ask and the query builder (spec section 19). Both need a connection. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'
import { reportKeys, reportPaths, type QueryResult, type Report } from './reports'

export type AskResponse = Schemas['AskResponse']

export const askPaths = {
  ask: (ws: string) => `/api/workspaces/${ws}/ask/`,
  examples: (ws: string) => `/api/workspaces/${ws}/ask/examples/`,
}

export function useAskExamples(ws: string) {
  return useQuery({
    queryKey: ['ask-examples', ws],
    queryFn: () => api<{ examples: string[] }>(askPaths.examples(ws)),
    staleTime: 5 * 60_000,
  })
}

export function useAsk(ws: string) {
  return useMutation({
    mutationFn: (question: string) => api<AskResponse>(askPaths.ask(ws), { method: 'POST', body: { question } }),
  })
}

/** Run an edited query: no AI call (the chips and the builder use this). */
export function useRunQuery(ws: string) {
  return useMutation({
    mutationFn: (query: unknown) => api<QueryResult>(reportPaths.query(ws), { method: 'POST', body: { query } }),
  })
}

export function useCreateReport(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['ReportRequest']) => api<Report>(reportPaths.list(ws), { method: 'POST', body }),
    onSuccess: () => void client.invalidateQueries({ queryKey: reportKeys.list(ws) }),
  })
}
