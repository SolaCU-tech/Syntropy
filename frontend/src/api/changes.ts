/** Suggestions (change proposals) and the data-quality panel (spec section 19, FR-15 to FR-17, FR-23). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, ApiError, type Schemas } from './client'

export type Proposal = Schemas['ChangeProposal']
export type Impact = Schemas['Impact']
export type Quality = Schemas['Quality']
export type QualityTable = Schemas['QualityTable']
export type QualityFinding = Schemas['QualityFinding']
export type ProposalAction = 'approve' | 'decline' | 'later' | 'undo'
export type ProposalGroup = 'open' | 'pending' | 'done'

export const changePaths = {
  list: (ws: string, status: ProposalGroup) => `/api/workspaces/${ws}/changes/?status=${status}`,
  action: (ws: string, id: string, action: ProposalAction) => `/api/workspaces/${ws}/changes/${id}/${action}/`,
  scan: (ws: string) => `/api/workspaces/${ws}/changes/scan/`,
  quality: (ws: string) => `/api/workspaces/${ws}/quality/`,
}

export const changeKeys = {
  all: (ws: string) => ['changes', ws] as const,
  list: (ws: string, status: ProposalGroup) => ['changes', ws, status] as const,
  quality: (ws: string) => ['quality', ws] as const,
}

export function useProposals(ws: string, status: ProposalGroup, enabled = true) {
  return useQuery({
    queryKey: changeKeys.list(ws, status),
    queryFn: () => api<Proposal[]>(changePaths.list(ws, status)),
    enabled,
  })
}

export function useQuality(ws: string, enabled = true) {
  return useQuery({ queryKey: changeKeys.quality(ws), queryFn: () => api<Quality>(changePaths.quality(ws)), enabled })
}

/** Check the data now; new fixes join the feed. */
export function useScan(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<{ created: number }>(changePaths.scan(ws), { method: 'POST' }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: changeKeys.all(ws) })
      void client.invalidateQueries({ queryKey: changeKeys.quality(ws) })
    },
  })
}

/**
 * Approve, decline, set aside or undo. Approving or undoing changes the structure and records,
 * so everything that reads them is fetched again. A 409 means the structure moved since the
 * suggestion was made: its preview was worked out again and comes back in the error.
 */
export function useProposalAction(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: ProposalAction }) =>
      api<Proposal>(changePaths.action(ws, id, action), { method: 'POST' }),
    onSettled: (_data, _error, { action }) => {
      void client.invalidateQueries({ queryKey: changeKeys.all(ws) })
      void client.invalidateQueries({ queryKey: changeKeys.quality(ws) })
      if (action === 'approve' || action === 'undo') void client.invalidateQueries()
    },
  })
}

/** The updated proposal a 409 carries, if any. */
export function staleProposal(error: unknown): Proposal | undefined {
  return error instanceof ApiError && error.code === 'structure_changed' ? (error.body.proposal as Proposal) : undefined
}

/** A restructuring change (Phase 7): rename, retire, change a type, move or split fields. */
export type Restructure =
  | { op: 'rename'; table: string; field?: string; label: string }
  | { op: 'retire_field'; table: string; field: string }
  | { op: 'change_type'; table: string; field: string; to: ChangeTo }
  | { op: 'move_fields'; table: string; fields: string[]; via: string }
  | { op: 'split_table'; table: string; fields: string[]; title: string; label: string; link_label?: string }

export type ChangeTo = 'text' | 'integer' | 'decimal' | 'money' | 'date' | 'boolean'

/** Propose a restructuring. The data is checked now; a refusal says why, in plain words. */
export function useRestructure(ws: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (operation: Restructure) =>
      api<Proposal>(`/api/workspaces/${ws}/changes/`, { method: 'POST', body: { operation } }),
    onSuccess: () => void client.invalidateQueries({ queryKey: changeKeys.all(ws) }),
  })
}
