/**
 * Custom dashboards (FR-24): saved reports on a grid with one date range. Each tile runs its
 * report through the reports API, so a tile shows exactly what the report shows.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'

export type Dashboard = Schemas['Dashboard']
export type Tile = Schemas['Tile']
export type DashboardChange = Schemas['PatchedDashboardRequest']

export const dashboardPaths = {
  list: (ws: string) => `/api/workspaces/${ws}/dashboards/`,
  detail: (ws: string, id: string) => `/api/workspaces/${ws}/dashboards/${id}/`,
}

export const dashboardKeys = {
  list: (ws: string) => ['dashboards', ws] as const,
  detail: (ws: string, id: string) => ['dashboard', ws, id] as const,
}

export function useDashboards(ws: string) {
  return useQuery({ queryKey: dashboardKeys.list(ws), queryFn: () => api<Dashboard[]>(dashboardPaths.list(ws)) })
}

export function useDashboard(ws: string, id: string) {
  return useQuery({ queryKey: dashboardKeys.detail(ws, id), queryFn: () => api<Dashboard>(dashboardPaths.detail(ws, id)) })
}

export function useCreateDashboard(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Schemas['DashboardRequest']) => api<Dashboard>(dashboardPaths.list(ws), { method: 'POST', body }),
    onSuccess: (made) => {
      client.setQueryData(dashboardKeys.detail(ws, made.id), made)
      client.setQueryData<Dashboard[]>(dashboardKeys.list(ws), (list) => (list ? [...list, made] : list))
    },
  })
}

export function useUpdateDashboard(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, change }: { id: string; change: DashboardChange }) =>
      api<Dashboard>(dashboardPaths.detail(ws, id), { method: 'PATCH', body: change }),
    onSuccess: (saved) => {
      client.setQueryData(dashboardKeys.detail(ws, saved.id), saved)
      client.setQueryData<Dashboard[]>(dashboardKeys.list(ws), (list) => list?.map((d) => (d.id === saved.id ? saved : d)))
    },
  })
}

export function useDeleteDashboard(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(dashboardPaths.detail(ws, id), { method: 'DELETE' }),
    onSuccess: (_, id) => {
      client.setQueryData<Dashboard[]>(dashboardKeys.list(ws), (list) => list?.filter((d) => d.id !== id))
      client.removeQueries({ queryKey: dashboardKeys.detail(ws, id) })
    },
  })
}
