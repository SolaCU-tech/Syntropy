import { AlertTriangle, FileSpreadsheet, Trash2 } from 'lucide-react'

import { errorMessage, useDeleteFile, useUpdateFile, type SheetProfile, type SourceFile } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'

import { fileSize, plural } from './labels'

/** One uploaded file: its sheets, counts, a five-row preview and include toggles (spec section 16). */
export function FileCard({ ws, file }: { ws: string; file: SourceFile }) {
  const toast = useToast()
  const update = useUpdateFile(ws)
  const remove = useDeleteFile(ws)
  const excluded = file.sheets.filter((s) => !s.included).map((s) => s.name)

  const toggle = (sheet: SheetProfile) => {
    const next = sheet.included ? [...excluded, sheet.name] : excluded.filter((n) => n !== sheet.name)
    update.mutate({ id: file.id, excluded: next }, { onError: (e) => toast(errorMessage(e)) })
  }

  return (
    <Card className="p-4">
      <div className="flex items-start gap-3">
        <FileSpreadsheet className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium" title={file.name}>
            {file.name}
          </p>
          <p className="text-sm text-text-secondary">
            {fileSize(file.size)}
            {file.status === 'ready' && ` · ${plural(file.sheets.length, 'sheet')}`}
          </p>
        </div>
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Remove ${file.name}`}
          disabled={remove.isPending}
          onClick={() => remove.mutate(file.id, { onError: (e) => toast(errorMessage(e)) })}
        >
          <Trash2 />
        </Button>
      </div>

      {file.status === 'unreadable' ? (
        <p className="mt-3 flex items-start gap-2 rounded-md bg-danger/10 p-3 text-sm text-danger">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {file.error || "We couldn't read this file."} Remove it and try another copy.
        </p>
      ) : (
        <ul className="mt-3 flex flex-col gap-3">
          {file.sheets.map((sheet) => (
            <SheetRow key={sheet.name} sheet={sheet} onToggle={() => toggle(sheet)} busy={update.isPending} />
          ))}
        </ul>
      )}
    </Card>
  )
}

function SheetRow({ sheet, onToggle, busy }: { sheet: SheetProfile; onToggle: () => void; busy: boolean }) {
  const headers = sheet.columns.map((c) => c.name)
  return (
    <li className="rounded-md border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex min-h-11 items-center gap-2 font-medium sm:min-h-0">
          <input type="checkbox" className="size-4 accent-primary" checked={sheet.included} disabled={busy} onChange={onToggle} />
          {sheet.name}
        </label>
        <span className="text-sm text-text-secondary">
          {plural(sheet.row_count, 'row')}, {plural(sheet.column_count, 'column')}
        </span>
        {!sheet.included && <Badge>Left out</Badge>}
      </div>
      {sheet.problems.length > 0 && (
        <ul className="mt-2 flex flex-col gap-1">
          {sheet.problems.map((p) => (
            <li key={p.code} className="flex items-start gap-2 text-sm text-warning-text">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              {p.message}
            </li>
          ))}
        </ul>
      )}
      {sheet.preview.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-sm text-primary">Preview the first rows</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr>
                  {headers.map((h, i) => (
                    <th key={i} className="border-b px-2 py-1 font-medium whitespace-nowrap">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sheet.preview.map((row, r) => (
                  <tr key={r}>
                    {headers.map((_, c) => (
                      <td key={c} className="border-b px-2 py-1 whitespace-nowrap text-text-secondary">
                        {row[c] ?? ''}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </li>
  )
}
