import type { SSD, Table } from './ssd'

/**
 * Per-table access (spec section 5): owners and admins see every table; an editor or viewer
 * may be limited to some. `access` is the workspace's `table_access` (null means every table).
 */
export function visibleTables(ssd: SSD | null, access: readonly string[] | null | undefined): Table[] {
  if (!ssd) return []
  if (!access) return ssd.tables
  const allowed = new Set(access)
  return ssd.tables.filter((t) => allowed.has(t.id))
}

/** Tables whose record names a member may read: their own, and the ones those link to. */
export function readableTables(ssd: SSD | null, access: readonly string[] | null | undefined): Table[] {
  if (!ssd) return []
  if (!access) return ssd.tables
  const ids = new Set(access)
  for (const r of ssd.relationships ?? []) if (ids.has(r.from_table)) ids.add(r.to_table)
  return ssd.tables.filter((t) => ids.has(t.id))
}
