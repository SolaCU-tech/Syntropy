import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { api } from '@/api/client'
import { keys } from '@/api/hooks'
import { errorMessage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, Label, PageHeader, Textarea } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { canManageMembers } from '@/lib/roles'

import { useRouteTable } from './useTable'

type RuleField = {
  id: string
  label: string
  type: string
  rule: Record<string, unknown> | null
  words: string | null
  origin: string | null
  live: boolean
  can_have_rule: boolean
  check?: { status: string; agreed: number; differed: number } | null
}

type TableRules = {
  table: { id: string; label: string }
  fields: RuleField[]
  links: { field: string; table: string; fields: string[] }[]
  linked_here: { table: string; by: string; fields: string[] }[]
}

const ORIGINS: Record<string, string> = {
  formula: 'From your formula',
  data: 'Checked against your rows',
  ai: "AI's reasoning, not yet checked",
  manual: 'Set by you',
}

const rulesPath = (ws: string, table: string) => `/api/workspaces/${ws}/tables/${table}/rules/`

/** "Worked-out values" in a table's settings (ADR-32): how each field is worked out, for
 * owners and admins to add, change, confirm or remove. */
export function RulesPage() {
  const table = useRouteTable()
  const { workspace } = useWorkspace()
  if (!table) return <EmptyState title="We couldn't find that table" />
  if (!canManageMembers(workspace.role)) {
    return <EmptyState title="Only owners and admins can change how values are worked out" />
  }
  return <RulesInner tableId={table.id} tableKey={table.key} />
}

function sheet(label: string) {
  return /^[A-Za-z_][\w.]*$/.test(label) ? label : `'${label.replace(/'/g, "''")}'`
}

function RulesInner({ tableId, tableKey }: { tableId: string; tableKey: string }) {
  const { workspace } = useWorkspace()
  const client = useQueryClient()
  const toast = useToast()
  const path = rulesPath(workspace.id, tableId)
  const query = useQuery({ queryKey: ['rules', workspace.id, tableId], queryFn: () => api<TableRules>(path) })
  const [editing, setEditing] = useState<string | null>(null)

  const change = useMutation({
    mutationFn: ({ field, method, suffix = '' }: { field: string; method: 'DELETE' | 'POST'; suffix?: string }) =>
      api<TableRules>(`${path}${field}/${suffix}`, { method }),
    onSuccess: (data) => {
      client.setQueryData(['rules', workspace.id, tableId], data)
      void client.invalidateQueries({ queryKey: keys.schema(workspace.id) })
    },
    onError: (e) => toast(errorMessage(e)),
  })

  if (query.isPending) return <p className="text-text-secondary">Loading…</p>
  if (query.isError || !query.data) return <EmptyState title="We couldn't load this table's settings" />
  const data = query.data

  return (
    <div className="flex flex-col gap-4">
      <Link to={`/w/${workspace.slug}/tables/${tableKey}`} className="flex items-center gap-1 text-sm text-text-secondary">
        <ChevronLeft className="size-4" /> {data.table.label}
      </Link>
      <PageHeader
        title="Worked-out values"
        description="How values in this table are worked out from other values, so nobody has to type them. Write a rule like a spreadsheet formula, with field names in square brackets."
      />
      <Card className="divide-y">
        {data.fields
          .filter((f) => f.rule || f.can_have_rule)
          .map((f) => (
            <div key={f.id} className="flex flex-col gap-2 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-medium">{f.label}</h3>
                {f.origin && ORIGINS[f.origin] && <Badge>{ORIGINS[f.origin]}</Badge>}
                <div className="ml-auto flex gap-2">
                  {f.origin === 'ai' && (
                    <Button size="sm" variant="outline" disabled={change.isPending} onClick={() => change.mutate({ field: f.id, method: 'POST', suffix: 'confirm/' })}>
                      This is right
                    </Button>
                  )}
                  <Button size="sm" variant="outline" onClick={() => setEditing(editing === f.id ? null : f.id)}>
                    {f.rule ? 'Change' : 'Work it out'}
                  </Button>
                  {f.rule && (
                    <Button size="sm" variant="ghost" disabled={change.isPending} onClick={() => change.mutate({ field: f.id, method: 'DELETE' })}>
                      Type it in instead
                    </Button>
                  )}
                </div>
              </div>
              <p className="text-sm text-text-secondary">
                {f.words ? `Worked out: ${f.words}.` : 'Typed in.'}
                {f.rule && !f.live && ' Filled in when a record is saved and kept as it was on the day.'}
                {f.rule && f.live && ' Always up to date; never typed.'}
              </p>
              {f.check && <p className="text-sm text-text-secondary">{checkText(f.check)}</p>}
              {editing === f.id && (
                <RuleEditor
                  path={`${path}${f.id}/`}
                  field={f}
                  data={data}
                  onSaved={(next) => {
                    client.setQueryData(['rules', workspace.id, tableId], next)
                    void client.invalidateQueries({ queryKey: keys.schema(workspace.id) })
                    setEditing(null)
                    toast(`${f.label} is worked out now.`)
                  }}
                />
              )}
            </div>
          ))}
      </Card>
    </div>
  )
}

function RuleEditor({
  path,
  field,
  data,
  onSaved,
}: {
  path: string
  field: RuleField
  data: TableRules
  onSaved: (data: TableRules) => void
}) {
  const [formula, setFormula] = useState('=')
  const [preview, setPreview] = useState<{ words: string } | { error: string } | null>(null)
  const check = useMutation({
    mutationFn: () => api<{ words: string; kind: string }>(`${path}preview/`, { method: 'POST', body: { formula } }),
    onSuccess: (r) => setPreview({ words: r.words }),
    onError: (e) => setPreview({ error: errorMessage(e) }),
  })
  const save = useMutation({
    mutationFn: () => api<TableRules>(path, { method: 'PUT', body: { formula } }),
    onSuccess: onSaved,
    onError: (e) => setPreview({ error: errorMessage(e) }),
  })
  const insert = (text: string) => {
    setFormula((f) => (f.endsWith('=') || f.endsWith('(') || /[\s+\-*/,]$/.test(f) ? f + text : `${f} ${text}`))
    setPreview(null)
  }
  const own = data.fields.filter((f) => f.id !== field.id && f.type !== 'reference')
  const id = `rule-${field.id}`

  return (
    <div className="flex flex-col gap-3 rounded-md bg-canvas p-3">
      <Label htmlFor={id}>How {field.label} is worked out</Label>
      <Textarea
        id={id}
        value={formula}
        rows={2}
        className="font-mono"
        onChange={(e) => {
          setFormula(e.target.value)
          setPreview(null)
        }}
      />
      <div className="flex flex-col gap-1 text-sm">
        <span className="text-text-secondary">Fields of this record:</span>
        <div className="flex flex-wrap gap-1">
          {own.map((f) => (
            <Button key={f.id} size="sm" variant="outline" type="button" onClick={() => insert(`[${f.label}]`)}>
              {f.label}
            </Button>
          ))}
        </div>
        {data.links.map((link) => (
          <div key={link.field} className="mt-1 flex flex-col gap-1">
            <span className="text-text-secondary">From the linked {link.field.toLowerCase()}:</span>
            <div className="flex flex-wrap gap-1">
              {link.fields.map((name) => (
                <Button key={name} size="sm" variant="outline" type="button" onClick={() => insert(`[${link.field}].[${name}]`)}>
                  {name}
                </Button>
              ))}
            </div>
          </div>
        ))}
        {data.linked_here.map((source) => (
          <div key={`${source.table}:${source.by}`} className="mt-1 flex flex-col gap-1">
            <span className="text-text-secondary">Totals from {source.table} that link here:</span>
            <div className="flex flex-wrap gap-1">
              <Button size="sm" variant="outline" type="button" onClick={() => insert(`COUNTIF(${sheet(source.table)}![${source.by}],[${titleOf(data)}])`)}>
                How many
              </Button>
              {source.fields.map((name) => (
                <Button
                  key={name}
                  size="sm"
                  variant="outline"
                  type="button"
                  onClick={() => insert(`SUMIFS(${sheet(source.table)}![${name}],${sheet(source.table)}![${source.by}],[${titleOf(data)}])`)}
                >
                  Total {name.toLowerCase()}
                </Button>
              ))}
            </div>
          </div>
        ))}
      </div>
      {preview && 'words' in preview && (
        <p className="text-sm" role="status">
          {field.label} will be: <strong>{preview.words}</strong>.
        </p>
      )}
      {preview && 'error' in preview && (
        <p className="text-sm text-danger" role="alert">
          {preview.error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="button" variant="outline" disabled={check.isPending || formula.trim().length < 2} onClick={() => check.mutate()}>
          Check
        </Button>
        <Button type="button" disabled={save.isPending || !preview || !('words' in preview)} onClick={() => save.mutate()}>
          Save
        </Button>
      </div>
    </div>
  )
}

function titleOf(data: TableRules): string {
  return data.fields.find((f) => f.type === 'text')?.label ?? data.fields[0]?.label ?? ''
}

function checkText(check: NonNullable<RuleField['check']>): string {
  const seen = check.agreed + check.differed
  if (check.status === 'checked') return `Checked on your first ${seen} records: everyone kept the worked-out value.`
  if (check.status === 'differed') return `Changed by hand on ${check.differed} of your first ${seen} records. Check the rule.`
  if (check.status === 'asked') return 'Your first records are in. Look at them, then confirm the rule or change it.'
  return `We'll check this on your first 5 records (${seen} so far).`
}
