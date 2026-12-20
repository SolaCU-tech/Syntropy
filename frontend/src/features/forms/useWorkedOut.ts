import { useEffect, useMemo, useState } from 'react'
import { useWatch, type UseFormReturn } from 'react-hook-form'

import { api } from '@/api/client'
import { useWorkspace } from '@/features/workspace/context'
import { cleanField, type FormValues } from '@/lib/form-schema'
import { isFilled, type Table, type Values } from '@/lib/ssd'

const DELAY_MS = 300

/**
 * Worked-out values for a record being typed in (ADR-32): the server works them out from what
 * has been typed so far, using the same rules it applies on saving.
 *
 * Filled-in values (a unit price from the product) are put into their inputs while the person
 * hasn't typed one of their own, so they can still change them. Live values (a line total)
 * are returned for the form to show. Offline, nothing is previewed; the server works the
 * values out when the record syncs.
 *
 * On an edit, filled-in inputs keep the record's value (prices stay as on the day); the
 * server fills them in again on saving only when something they depend on changed.
 */
export function useWorkedOut(
  table: Table,
  form: UseFormReturn<FormValues, unknown, Values>,
  { editing = false }: { editing?: boolean } = {},
): { live: Values; strip: (values: Values) => Values } {
  const { workspace } = useWorkspace()
  const hasRules = useMemo(() => table.fields.some((f) => f.rule), [table])
  const watched = useWatch({ control: form.control })
  const [shown, setShown] = useState<Values>({})
  // Inputs we filled in ourselves, so they keep following the rule until the person types.
  const [ours] = useState(() => new Map<string, unknown>())

  const typed = useMemo(() => {
    const values: Values = {}
    for (const field of table.fields) {
      const raw = (watched as FormValues)[field.id]
      if (raw === undefined || raw === '' || raw === null) continue
      if (isFilled(field) && ours.has(field.id) && ours.get(field.id) === raw) continue
      const result = cleanField({ ...field, required: false }, raw)
      if ('value' in result && result.value !== null) values[field.id] = result.value as Values[string]
    }
    return values
  }, [table, watched, ours])
  const key = JSON.stringify(typed)

  useEffect(() => {
    if (!hasRules || !navigator.onLine) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      api<{ values: Values }>(`/api/workspaces/${workspace.id}/tables/${table.id}/records/preview/`, {
        method: 'POST',
        body: { values: JSON.parse(key) as Values },
        signal: controller.signal,
      })
        .then(({ values }) => {
          setShown(values)
          for (const field of table.fields) {
            if (editing || !isFilled(field) || !(field.id in values)) continue
            const current = form.getValues(field.id)
            const untouched = current === '' || current === undefined || current === null || ours.get(field.id) === current
            const next = values[field.id] === null || values[field.id] === undefined ? '' : String(values[field.id])
            if (untouched && current !== next) {
              ours.set(field.id, next)
              form.setValue(field.id, next, { shouldDirty: false, shouldValidate: false })
            }
          }
        })
        .catch(() => {
          // Offline or a half-typed value: the server works it out on saving.
        })
    }, DELAY_MS)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [hasRules, key, table, workspace.id, form, editing, ours])

  // Values we filled in are left for the server to work out on saving, so a price that
  // changed in between isn't taken for a change by hand.
  const strip = (values: Values): Values => {
    const out = { ...values }
    for (const [id, filled] of ours) {
      if (String(out[id] ?? '') === String(filled)) delete out[id]
    }
    return out
  }
  return { live: shown, strip }
}
