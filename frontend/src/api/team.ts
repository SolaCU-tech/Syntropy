/**
 * Settings, members and Activity (spec sections 5, 11, 15 and 18). These need a connection
 * and use the API directly.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { db, hasDB } from '@/features/sync/db'

import { api, paths, type Schemas, type Workspace } from './client'
import { keys } from './hooks'

export type Members = Schemas['Members']
export type Member = Schemas['Member']
export type Invitation = Schemas['Invitation']
export type InvitationPreview = Schemas['InvitationPreview']
export type InviteRequest = Schemas['InviteRequestRequest']
export type MemberChange = Schemas['PatchedMemberUpdateRequest']
export type WorkspaceChange = Schemas['PatchedWorkspaceUpdateRequest']
export type AuditEvent = Schemas['AuditEvent']
export type AuditPage = Schemas['AuditPage']
export type AIUsage = Schemas['AIUsage']
export type DeletedWorkspace = Schemas['DeletedWorkspace']
export type MySettings = Schemas['MySettings']

const ws = (id: string) => `/api/workspaces/${id}`

export const teamPaths = {
  members: (id: string) => `${ws(id)}/members/`,
  invite: (id: string) => `${ws(id)}/members/invite/`,
  member: (id: string, member: number) => `${ws(id)}/members/${member}/`,
  invitation: (id: string, invitation: string) => `${ws(id)}/invitations/${invitation}/`,
  preview: (token: string) => `/api/invitations/${encodeURIComponent(token)}/`,
  accept: '/api/invitations/accept/',
  activity: (id: string) => `${ws(id)}/activity/`,
  aiUsage: (id: string) => `${ws(id)}/ai-usage/`,
  deleteWorkspace: (id: string) => `${ws(id)}/delete/`,
  restoreWorkspace: (id: string) => `${ws(id)}/restore/`,
  deletedWorkspaces: '/api/workspaces/deleted/',
  mySettings: (id: string) => `${ws(id)}/me/`,
}

export const teamKeys = {
  members: (id: string) => ['members', id] as const,
  activity: (id: string, params: string) => ['activity', id, params] as const,
  aiUsage: (id: string) => ['ai-usage', id] as const,
  deleted: ['workspaces', 'deleted'] as const,
  mySettings: (id: string) => ['my-settings', id] as const,
}

export function useMembers(id: string, enabled = true) {
  return useQuery({ queryKey: teamKeys.members(id), enabled, queryFn: () => api<Members>(teamPaths.members(id)) })
}

function useMembersMutation<T>(id: string, request: (vars: T) => Promise<Members | undefined>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: (members) => {
      if (members) client.setQueryData(teamKeys.members(id), members)
      else void client.invalidateQueries({ queryKey: teamKeys.members(id) })
    },
  })
}

export function useInvite(id: string) {
  return useMembersMutation(id, (body: InviteRequest) => api<Members>(teamPaths.invite(id), { method: 'POST', body }))
}

export function useChangeMember(id: string) {
  return useMembersMutation(id, ({ member, change }: { member: number; change: MemberChange }) =>
    api<Members>(teamPaths.member(id, member), { method: 'PATCH', body: change }),
  )
}

export function useRemoveMember(id: string) {
  return useMembersMutation(id, (member: number) => api<undefined>(teamPaths.member(id, member), { method: 'DELETE' }))
}

export function useRevokeInvitation(id: string) {
  return useMembersMutation(id, (invitation: string) =>
    api<undefined>(teamPaths.invitation(id, invitation), { method: 'DELETE' }),
  )
}

export function useUpdateWorkspace(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (change: WorkspaceChange) => api<Workspace>(paths.workspace(id), { method: 'PATCH', body: change }),
    onSuccess: (workspace) => {
      client.setQueryData<Workspace[]>(keys.workspaces, (list) => list?.map((w) => (w.id === workspace.id ? workspace : w)))
    },
  })
}

/** Your own settings in this workspace, such as the weekly digest email. */
export function useMySettings(id: string) {
  return useQuery({ queryKey: teamKeys.mySettings(id), queryFn: () => api<MySettings>(teamPaths.mySettings(id)) })
}

export function useUpdateMySettings(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (change: { weekly_digest: boolean }) => api<MySettings>(teamPaths.mySettings(id), { method: 'PATCH', body: change }),
    onSuccess: (settings) => client.setQueryData(teamKeys.mySettings(id), settings),
  })
}

/** The owner deletes the business (docs/data-governance.md): hidden now, purged after 30 days. */
export function useDeleteWorkspace(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (confirmName: string) =>
      api<DeletedWorkspace>(teamPaths.deleteWorkspace(id), { method: 'POST', body: { confirm_name: confirmName } }),
    onSuccess: async () => {
      // Its records shouldn't stay readable offline on this device.
      if (hasDB()) await db().cache.where('workspace_id').equals(id).delete()
      client.setQueryData<Workspace[]>(keys.workspaces, (list) => list?.filter((w) => w.id !== id))
      void client.invalidateQueries({ queryKey: teamKeys.deleted })
    },
  })
}

/** Businesses you own that were deleted and can still be restored. */
export function useDeletedWorkspaces(enabled = true) {
  return useQuery({ queryKey: teamKeys.deleted, enabled, queryFn: () => api<DeletedWorkspace[]>(teamPaths.deletedWorkspaces) })
}

export function useRestoreWorkspace() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<Workspace>(teamPaths.restoreWorkspace(id), { method: 'POST' }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: keys.workspaces })
    },
  })
}

export function useActivity(id: string, params: URLSearchParams) {
  const query = params.toString()
  return useQuery({
    queryKey: teamKeys.activity(id, query),
    queryFn: () => api<AuditPage>(`${teamPaths.activity(id)}?${query}`),
    placeholderData: keepPreviousData,
  })
}

export function useAIUsage(id: string, enabled = true) {
  return useQuery({ queryKey: teamKeys.aiUsage(id), enabled, queryFn: () => api<AIUsage>(teamPaths.aiUsage(id)) })
}

export function useInvitationPreview(token: string) {
  return useQuery({ queryKey: ['invitation', token], queryFn: () => api<InvitationPreview>(teamPaths.preview(token)), retry: false })
}

export function useAcceptInvitation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (token: string) => api<Workspace>(teamPaths.accept, { method: 'POST', body: { token } }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.workspaces }),
  })
}

export const ROLE_LABELS: Record<Member['role'], string> = {
  owner: 'Owner',
  admin: 'Admin',
  editor: 'Editor',
  viewer: 'Viewer',
}

/** What each role may do, in owner language (spec section 5). */
export const ROLE_HELP: Record<Member['role'], string> = {
  owner: 'Everything, including billing and deleting the workspace.',
  admin: 'Everything except billing, deleting the workspace and approving structure changes.',
  editor: 'Adds and edits records, asks questions and saves reports.',
  viewer: 'Looks at records, asks questions and runs reports.',
}
