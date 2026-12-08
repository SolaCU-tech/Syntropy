/** Insight cards and the Home KPI row (spec sections 18 and 19). Both need a connection. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'

export type Insight = Schemas['Insight']
export type InsightNumber = Schemas['InsightNumber']
export type InsightLink = Schemas['InsightLink']
export type InsightChart = Schemas['InsightChart']
export type Kpi = Schemas['Kpi']

export const insightPaths = {
  list: (ws: string) => `/api/workspaces/${ws}/insights/`,
  refresh: (ws: string) => `/api/workspaces/${ws}/insights/refresh/`,
  dismiss: (ws: string, id: string) => `/api/workspaces/${ws}/insights/${id}/dismiss/`,
  snooze: (ws: string, id: string) => `/api/workspaces/${ws}/insights/${id}/snooze/`,
  kpis: (ws: string) => `/api/workspaces/${ws}/kpis/`,
}

export const insightKeys = {
  list: (ws: string) => ['insights', ws] as const,
  kpis: (ws: string) => ['kpis', ws] as const,
}

export function useInsights(ws: string, enabled = true) {
  return useQuery({ queryKey: insightKeys.list(ws), queryFn: () => api<Insight[]>(insightPaths.list(ws)), enabled })
}

export function useKpis(ws: string, enabled = true) {
  return useQuery({ queryKey: insightKeys.kpis(ws), queryFn: () => api<Kpi[]>(insightPaths.kpis(ws)), enabled })
}

export function useRefreshInsights(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<Insight[]>(insightPaths.refresh(ws), { method: 'POST' }),
    onSuccess: (cards) => {
      client.setQueryData(insightKeys.list(ws), cards)
      void client.invalidateQueries({ queryKey: insightKeys.kpis(ws) })
    },
  })
}

/** Dismiss or snooze: either way the card leaves the list. */
export function useHideInsight(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, days }: { id: string; days?: 1 | 7 | 30 }) =>
      days
        ? api<Insight>(insightPaths.snooze(ws, id), { method: 'POST', body: { days } })
        : api<Insight>(insightPaths.dismiss(ws, id), { method: 'POST' }),
    onSuccess: (card) => client.setQueryData<Insight[]>(insightKeys.list(ws), (list) => list?.filter((c) => c.id !== card.id)),
  })
}

/** The table view that lists the records behind a card or KPI. */
export function linkPath(base: string, link: InsightLink): string {
  const params = new URLSearchParams()
  if (link.filter) params.set('filter', JSON.stringify(link.filter))
  if (link.ordering) params.set('ordering', link.ordering)
  const query = params.toString()
  return `${base}/tables/${link.table}${query ? `?${query}` : ''}`
}
