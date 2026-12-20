import { Download, Loader2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'

import { isNetworkError } from '@/api/client'
import { downloadExport } from '@/api/exports'
import { Button } from '@/components/ui/button'
import { useToast } from '@/components/toast-context'

type Props = {
  path: string
  params?: URLSearchParams
  fallbackName: string
  children: ReactNode
  label?: string
}

/** Downloads one export (spec FR-19). Only owners and admins are shown it (section 5). */
export function ExportButton({ path, params, fallbackName, children, label }: Props) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try {
      await downloadExport(path, params, fallbackName)
    } catch (error) {
      toast(isNetworkError(error) ? 'Exports need a connection.' : (error as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button variant="outline" size="sm" onClick={run} disabled={busy} aria-label={label}>
      {busy ? <Loader2 className="animate-spin" /> : <Download />} {children}
    </Button>
  )
}
