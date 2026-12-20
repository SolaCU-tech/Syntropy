import type { Workspace } from '@/api/client'

/** Owners, admins and editors can save reports and hide insight cards for the workspace. */
export function canSaveReports(role: Workspace['role'] | undefined): boolean {
  return role === 'owner' || role === 'admin' || role === 'editor'
}

/** Owners and admins manage members, invitations, workspace settings and AI usage. */
export function canManageMembers(role: Workspace['role'] | undefined): boolean {
  return role === 'owner' || role === 'admin'
}

/** Owners and admins export tables and reports to CSV and PDF (spec section 5). */
export function canExport(role: Workspace['role'] | undefined): boolean {
  return role === 'owner' || role === 'admin'
}
