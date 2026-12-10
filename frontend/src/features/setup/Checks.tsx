import { AlertTriangle, Check, FileSpreadsheet } from 'lucide-react'
import { useState } from 'react'

import { errorMessage, useResolve, type Decision, type ReviewGroup, type ReviewItem } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, Input, Select } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'

import { choiceLabel } from './labels'

const SHOWN = 10

function useDecide(ws: string) {
  const resolve = useResolve(ws)
  const toast = useToast()
  return {
    pending: resolve.isPending,
    decide: (decisions: Decision[]) => resolve.mutate(decisions, { onError: (e) => toast(errorMessage(e)) }),
  }
}

/** "Things to check": one batch decision per group plus per-row overrides (spec section 17). */
export function Checks({ ws, groups }: { ws: string; groups: ReviewGroup[] }) {
  if (groups.length === 0) {
    return (
      <Card className="flex items-center gap-3 p-4">
        <Check className="size-5 text-success" aria-hidden="true" /> Nothing needs your decision.
      </Card>
    )
  }
  return (
    <div className="flex flex-col gap-3">
      {groups.map((g) => (
        <Group key={`${g.kind}:${g.group_key}`} ws={ws} group={g} />
      ))}
    </div>
  )
}

function Group({ ws, group }: { ws: string; group: ReviewGroup }) {
  const { decide, pending } = useDecide(ws)
  const [all, setAll] = useState(false)
  const items = all ? group.items : group.items.slice(0, SHOWN)
  const oneQuestion = group.kind === 'ambiguous_date'

  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium">{group.title}</h3>
        {group.open > 0 ? <Badge tone="warning">{group.open} to decide</Badge> : <Badge tone="success">Done</Badge>}
        <span className="text-sm text-text-secondary">of {group.total}</span>
      </div>

      {group.open > 0 && group.choices.length > 0 && group.total > 1 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-md bg-canvas p-3">
          <span className="text-sm text-text-secondary">For all of these:</span>
          {group.choices.map((choice) => (
            <Button
              key={choice}
              size="sm"
              variant="outline"
              disabled={pending}
              onClick={() => decide([{ group: { kind: group.kind, group_key: group.group_key }, choice }])}
            >
              {choiceLabel(choice, group.items[0])}
            </Button>
          ))}
        </div>
      )}

      <ul className="mt-3 flex flex-col divide-y">
        {(oneQuestion ? items.slice(0, 1) : items).map((item) => (
          <ItemRow key={item.id} item={item} decide={decide} pending={pending} />
        ))}
      </ul>
      {!oneQuestion && group.items.length > SHOWN && (
        <Button variant="link" size="sm" className="px-0" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${group.items.length}`}
        </Button>
      )}
      {group.total > group.items.length && (
        <p className="text-sm text-text-secondary">Showing the first {group.items.length}. Use the batch choice above for the rest.</p>
      )}
    </Card>
  )
}

function Source({ item }: { item: ReviewItem }) {
  if (!item.source_file) return null
  const sheet = item.source_sheet && item.source_sheet !== item.source_file.replace(/\.[^.]+$/, '') ? `, sheet ${item.source_sheet}` : ''
  return (
    <p className="flex items-center gap-1 text-xs text-text-secondary">
      <FileSpreadsheet className="size-3.5" aria-hidden="true" />
      {item.source_file}
      {sheet}
      {item.source_row ? `, row ${item.source_row}` : ''}
    </p>
  )
}

export function ItemRow({ item, decide, pending }: { item: ReviewItem; decide: (d: Decision[]) => void; pending: boolean }) {
  const [typing, setTyping] = useState(false)
  const [value, setValue] = useState('')
  const options = (item.payload.options as { key: string; label: string }[] | undefined) ?? []
  const [option, setOption] = useState('')
  const decided = item.status === 'resolved' ? (item.resolution?.choice as string | undefined) : undefined
  const error = item.payload.error as string | undefined

  return (
    <li className="flex flex-col gap-2 py-3">
      <p>{item.message}</p>
      <Source item={item} />
      {error && decided && (
        <p className="flex items-center gap-1 text-sm text-warning-text">
          <AlertTriangle className="size-4" aria-hidden="true" /> {error}
        </p>
      )}
      {decided && !error ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Badge tone="success">
            <Check /> {choiceLabel(decided, item)}
            {item.resolution?.value ? `: ${String(item.resolution.value)}` : ''}
          </Badge>
          <Button variant="link" size="sm" className="px-0" disabled={pending} onClick={() => decide([{ item: item.id, choice: 'reopen' }])}>
            Change
          </Button>
        </div>
      ) : typing ? (
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!value.trim()) return
            decide([{ item: item.id, choice: 'value', value: value.trim() }])
            setTyping(false)
          }}
        >
          <Input aria-label="The right value" className="sm:w-56" value={value} maxLength={500} autoFocus onChange={(e) => setValue(e.target.value)} />
          <Button type="submit" size="sm" disabled={pending || !value.trim()}>
            Save
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setTyping(false)}>
            Cancel
          </Button>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {item.choices.map((choice) => {
            if (choice === 'value') {
              return (
                <Button key={choice} size="sm" variant="outline" disabled={pending} onClick={() => setTyping(true)}>
                  {choiceLabel(choice)}
                </Button>
              )
            }
            if (choice === 'use_option') {
              return (
                <span key={choice} className="flex gap-2">
                  <Select aria-label="Pick a choice" className="h-8 sm:w-44" value={option} onChange={(e) => setOption(e.target.value)}>
                    <option value="">Pick a choice…</option>
                    {options.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.label}
                      </option>
                    ))}
                  </Select>
                  <Button size="sm" disabled={pending || !option} onClick={() => decide([{ item: item.id, choice, option }])}>
                    Use it
                  </Button>
                </span>
              )
            }
            return (
              <Button key={choice} size="sm" variant={choice === item.payload.suggestion ? 'default' : 'outline'} disabled={pending} onClick={() => decide([{ item: item.id, choice }])}>
                {choiceLabel(choice, item)}
              </Button>
            )
          })}
        </div>
      )}
    </li>
  )
}

/** "What we assumed": lower-risk choices made automatically, each with Undo where it applies. */
/** Where a worked-out rule came from (ADR-32). */
const ORIGINS: Record<string, string> = {
  formula: 'From your formula',
  data: 'Checked against your rows',
  ai: "AI's reasoning, not yet checked",
}

export function Assumptions({ ws, items }: { ws: string; items: ReviewItem[] }) {
  const { decide, pending } = useDecide(ws)
  if (items.length === 0) return <p className="text-text-secondary">We didn't need to assume anything.</p>
  return (
    <Card className="p-4">
      <ul className="flex flex-col divide-y">
        {items.map((item) => {
          const undone = item.status === 'resolved' && item.resolution?.choice === 'undo'
          return (
            <li key={item.id} className="flex flex-wrap items-center gap-2 py-3">
              <div className="min-w-0 flex-1">
                <p className={undone ? 'text-text-secondary line-through' : undefined}>{item.message}</p>
                {typeof item.payload.origin === 'string' && ORIGINS[item.payload.origin] && (
                  <Badge className="mt-1">
                    {ORIGINS[item.payload.origin]}
                  </Badge>
                )}
                <Source item={item} />
              </div>
              {undone ? (
                <Button variant="ghost" size="sm" disabled={pending} onClick={() => decide([{ item: item.id, choice: 'reopen' }])}>
                  Redo
                </Button>
              ) : (
                item.choices.includes('undo') && (
                  <Button variant="outline" size="sm" disabled={pending} onClick={() => decide([{ item: item.id, choice: 'undo' }])}>
                    {choiceLabel('undo', item)}
                  </Button>
                )
              )}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}
