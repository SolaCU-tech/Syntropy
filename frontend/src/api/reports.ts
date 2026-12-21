/**
 * Saved and starter reports (spec section 10). Reports always run on the server against the
 * latest data, so they need a connection and use the API directly.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type Schemas } from './client'

export type Report = Schemas['Report']
export type ReportRun = Schemas['ReportRun']
export type QueryResult = Schemas['QueryResult']
export type QueryColumn = Schemas['QueryColumn']
export type Period = Schemas['Period']
export type PeriodName = Schemas['PeriodEnum']
export type ReportChange = Schemas['PatchedReportRequest']

export const reportPaths = {
  list: (ws: string) => `/api/workspaces/${ws}/reports/`,
  detail: (ws: string, id: string) => `/api/workspaces/${ws}/reports/${id}/`,
  run: (ws: string, id: string) => `/api/workspaces/${ws}/reports/${id}/run/`,
  schedule: (ws: string, id: string) => `/api/workspaces/${ws}/reports/${id}/schedule/`,
  query: (ws: string) => `/api/workspaces/${ws}/query/`,
}

export const reportKeys = {
  list: (ws: string) => ['reports', ws] as const,
  detail: (ws: string, id: string) => ['report', ws, id] as const,
  run: (ws: string, id: string, period: string, compare: boolean) => ['report-run', ws, id, period, compare] as const,
  schedule: (ws: string, id: string) => ['report-schedule', ws, id] as const,
}

/** Date ranges in owner language, in the order the picker shows them. */
export const PERIOD_LABELS: Partial<Record<PeriodName, string>> = {
  today: 'Today',
  this_week: 'This week',
  last_week: 'Last week',
  this_month: 'This month',
  last_month: 'Last month',
  last_30_days: 'Last 30 days',
  last_90_days: 'Last 90 days',
  this_quarter: 'This quarter',
  last_quarter: 'Last quarter',
  this_year: 'This year',
  last_year: 'Last year',
  last_365_days: 'Last 365 days',
  all: 'All time',
}

export function useReports(ws: string) {
  return useQuery({ queryKey: reportKeys.list(ws), queryFn: () => api<Report[]>(reportPaths.list(ws)) })
}

export function useReport(ws: string, id: string) {
  return useQuery({ queryKey: reportKeys.detail(ws, id), queryFn: () => api<Report>(reportPaths.detail(ws, id)) })
}

export function useRunReport(
  ws: string,
  id: string,
  { period, compare, enabled = true }: { period: string; compare: boolean; enabled?: boolean },
) {
  return useQuery({
    enabled,
    queryKey: reportKeys.run(ws, id, period, compare),
    queryFn: () => api<ReportRun>(reportPaths.run(ws, id), { method: 'POST', body: { period, compare } }),
    placeholderData: (previous) => previous,
  })
}

export function useUpdateReport(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, change }: { id: string; change: ReportChange }) =>
      api<Report>(reportPaths.detail(ws, id), { method: 'PATCH', body: change }),
    onSuccess: (report) => {
      client.setQueryData(reportKeys.detail(ws, report.id), report)
      client.setQueryData<Report[]>(reportKeys.list(ws), (list) => list?.map((r) => (r.id === report.id ? report : r)))
    },
  })
}

export function useDeleteReport(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(reportPaths.detail(ws, id), { method: 'DELETE' }),
    onSuccess: (_, id) => {
      client.setQueryData<Report[]>(reportKeys.list(ws), (list) => list?.filter((r) => r.id !== id))
      client.removeQueries({ queryKey: reportKeys.detail(ws, id) })
    },
  })
}

export type Frequency = 'daily' | 'weekly' | 'monthly'

export const FREQUENCY_LABELS: Record<Frequency, string> = {
  daily: 'Every morning, for yesterday',
  weekly: 'Every Monday, for last week',
  monthly: 'On the 1st, for last month',
}

/** My own "email me this report" setting (owners and admins). */
export function useReportSchedule(ws: string, id: string, enabled: boolean) {
  return useQuery({
    queryKey: reportKeys.schedule(ws, id),
    queryFn: () => api<{ frequency: Frequency | null }>(reportPaths.schedule(ws, id)),
    enabled,
  })
}

export function useSetReportSchedule(ws: string, id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (frequency: Frequency | null) =>
      api<{ frequency: Frequency | null }>(reportPaths.schedule(ws, id), { method: 'PUT', body: { frequency } }),
    onSuccess: (data) => client.setQueryData(reportKeys.schedule(ws, id), data),
  })
}
