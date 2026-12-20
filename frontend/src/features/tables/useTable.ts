import { useParams } from 'react-router'

import { tableByKey, type Table } from '@/lib/ssd'
import { useSSD, useWorkspace } from '@/features/workspace/context'

/** The table named by the :tableKey route parameter (URLs use the table key, spec section 15). */
export function useRouteTable(): Table | undefined {
  const { tableKey } = useParams()
  const { tables } = useWorkspace()
  const table = tableByKey(useSSD(), tableKey ?? '')
  // A table this member may not see looks like one that doesn't exist (spec section 5).
  return table && tables.some((t) => t.id === table.id) ? table : undefined
}
