/**
 * Onboarding, uploads, generation and review (spec sections 16 and 17). These screens always
 * need a connection, so they use the API directly rather than the offline cache.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, api, NetworkError, type Schemas } from './client'
import { keys as baseKeys } from './hooks'

export type BusinessProfile = Schemas['BusinessProfile']
export type SourceFile = Schemas['SourceFile']
export type SheetProfile = Schemas['SheetProfile']
export type GenerationJob = Schemas['GenerationJob']
export type Stage = Schemas['Stage']
export type Review = Schemas['Review']
export type ReviewItem = Schemas['ReviewItem']
export type ReviewGroup = Schemas['ReviewGroup']
export type ReviewTable = Schemas['ReviewTable']
export type ReviewField = Schemas['ReviewField']
export type Reconciliation = Schemas['Reconciliation']
export type Decision = Schemas['DecisionRequest']
export type StructureOperation = Schemas['StructureOperationRequest']
export type OnboardingStart = Schemas['OnboardingStartRequest']
export type Notification = Schemas['Notification']

export const setupPaths = {
  start: '/api/onboarding/',
  onboarding: (ws: string) => `/api/workspaces/${ws}/onboarding/`,
  files: (ws: string) => `/api/workspaces/${ws}/source-files/`,
  file: (ws: string, id: string) => `/api/workspaces/${ws}/source-files/${id}/`,
  jobs: (ws: string) => `/api/workspaces/${ws}/generation-jobs/`,
  retry: (ws: string, id: string) => `/api/workspaces/${ws}/generation-jobs/${id}/retry/`,
  review: (ws: string) => `/api/workspaces/${ws}/review/`,
  resolve: (ws: string) => `/api/workspaces/${ws}/review-items/resolve/`,
  structure: (ws: string) => `/api/workspaces/${ws}/review/structure/`,
  activate: (ws: string) => `/api/workspaces/${ws}/activate/`,
  notifications: '/api/notifications/',
  notificationsRead: '/api/notifications/read/',
}

export const setupKeys = {
  onboarding: (ws: string) => ['onboarding', ws] as const,
  files: (ws: string) => ['source-files', ws] as const,
  job: (ws: string) => ['generation-job', ws] as const,
  review: (ws: string) => ['review', ws] as const,
  notifications: ['notifications'] as const,
}

/** Jobs still in flight are polled every few seconds (spec section 12, long jobs). */
export const POLL_MS = 2000

export function isActive(job: GenerationJob | null | undefined): boolean {
  return !!job && (job.status === 'queued' || job.status === 'running')
}

/** Activation (publishing the design and importing the records) is under way. */
export function isActivating(job: GenerationJob | null | undefined): boolean {
  return !!job && (job.activation_status === 'queued' || job.activation_status === 'running')
}

export function useOnboarding(ws: string) {
  return useQuery({ queryKey: setupKeys.onboarding(ws), queryFn: () => api<BusinessProfile>(setupPaths.onboarding(ws)) })
}

export function useUpdateOnboarding(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Partial<Schemas['PatchedBusinessProfileRequest']>) =>
      api<BusinessProfile>(setupPaths.onboarding(ws), { method: 'PATCH', body }),
    onSuccess: (profile) => client.setQueryData(setupKeys.onboarding(ws), profile),
  })
}

export function useSourceFiles(ws: string) {
  return useQuery({ queryKey: setupKeys.files(ws), queryFn: () => api<SourceFile[]>(setupPaths.files(ws)) })
}

function csrfToken(): string | undefined {
  return document.cookie
    .split('; ')
    .find((c) => c.startsWith('csrftoken='))
    ?.split('=')[1]
}

/** Multipart upload; api() only sends JSON. */
export async function uploadFile(ws: string, file: File): Promise<SourceFile> {
  return postFile<SourceFile>(setupPaths.files(ws), file)
}

export async function postFile<T>(url: string, file: File, field = 'file', extra: Record<string, string> = {}): Promise<T> {
  const form = new FormData()
  form.append(field, file)
  for (const [key, value] of Object.entries(extra)) form.append(key, value)
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = csrfToken()
  if (token) headers['X-CSRFToken'] = token
  let response: Response
  try {
    response = await fetch(url, { method: 'POST', body: form, headers, credentials: 'same-origin' })
  } catch (error) {
    throw new NetworkError(error)
  }
  const data = (await response.json().catch(() => ({}))) as Record<string, unknown>
  if (!response.ok) throw new ApiError(response.status, data)
  return data as T
}

export function useUpload(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => uploadFile(ws, file),
    onSuccess: () => client.invalidateQueries({ queryKey: setupKeys.files(ws) }),
  })
}

export function useUpdateFile(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, excluded }: { id: string; excluded: string[] }) =>
      api<SourceFile>(setupPaths.file(ws, id), { method: 'PATCH', body: { excluded_sheets: excluded } }),
    onSuccess: () => client.invalidateQueries({ queryKey: setupKeys.files(ws) }),
  })
}

export function useDeleteFile(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(setupPaths.file(ws, id), { method: 'DELETE' }),
    onSuccess: () => client.invalidateQueries({ queryKey: setupKeys.files(ws) }),
  })
}

/** The latest generation job, or null if there has never been one. Polls while it runs. */
export function useLatestJob(ws: string, { poll = true }: { poll?: boolean } = {}) {
  return useQuery({
    queryKey: setupKeys.job(ws),
    queryFn: async () => {
      try {
        return await api<GenerationJob>(setupPaths.jobs(ws))
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },
    refetchInterval: (query) => (poll && (isActive(query.state.data) || isActivating(query.state.data)) ? POLL_MS : false),
  })
}

export function useStartGeneration(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<GenerationJob>(setupPaths.jobs(ws), { method: 'POST' }),
    onSuccess: (job) => {
      client.setQueryData(setupKeys.job(ws), job)
      void client.invalidateQueries({ queryKey: setupKeys.onboarding(ws) })
    },
  })
}

export function useRetryGeneration(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (jobId: string) => api<GenerationJob>(setupPaths.retry(ws, jobId), { method: 'POST' }),
    onSuccess: (job) => client.setQueryData(setupKeys.job(ws), job),
  })
}

export function useReview(ws: string, enabled = true) {
  return useQuery({ queryKey: setupKeys.review(ws), queryFn: () => api<Review>(setupPaths.review(ws)), enabled })
}

export function useResolve(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (decisions: Decision[]) => api<Review>(setupPaths.resolve(ws), { method: 'POST', body: { decisions } }),
    onSuccess: (review) => client.setQueryData(setupKeys.review(ws), review),
  })
}

export function useEditStructure(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (operations: StructureOperation[]) =>
      api<Review>(setupPaths.structure(ws), { method: 'POST', body: { operations } }),
    onSuccess: (review) => client.setQueryData(setupKeys.review(ws), review),
  })
}

/** Activate workspace: the server imports in the background; poll the job until it's done. */
export function useActivate(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<GenerationJob>(setupPaths.activate(ws), { method: 'POST' }),
    onSuccess: (job) => client.setQueryData(setupKeys.job(ws), job),
  })
}

export function useStartOnboarding() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: OnboardingStart) =>
      api<Schemas['OnboardingStartResponse']>(setupPaths.start, { method: 'POST', body }),
    onSuccess: () => client.invalidateQueries({ queryKey: baseKeys.workspaces }),
  })
}

export function useNotifications(enabled = true) {
  return useQuery({
    queryKey: setupKeys.notifications,
    queryFn: () => api<Notification[]>(setupPaths.notifications),
    enabled,
    refetchInterval: 60_000,
  })
}

export function useMarkNotificationsRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<void>(setupPaths.notificationsRead, { method: 'POST', body: {} }),
    onSuccess: () => client.invalidateQueries({ queryKey: setupKeys.notifications }),
  })
}

/** A plain-language message from any API error. */
export function errorMessage(error: unknown): string {
  if (error instanceof NetworkError) return 'This needs a connection. Check your internet and try again.'
  if (error instanceof ApiError) {
    const details = Object.values(error.details).flat()
    const first = details.find((d) => typeof d === 'string')
    return (first as string | undefined) ?? error.message
  }
  return 'Something went wrong. Please try again.'
}
