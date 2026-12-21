import { Loader2, Mail, Trash2, UserPlus } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'

import { ApiError, isNetworkError } from '@/api/client'
import {
  ROLE_HELP,
  ROLE_LABELS,
  useAIUsage,
  useChangeMember,
  useInvite,
  useMembers,
  useRemoveMember,
  useRevokeInvitation,
  useDeleteWorkspace,
  useMySettings,
  useUpdateMySettings,
  useUpdateWorkspace,
  type Invitation,
  type InviteRequest,
  type Member,
  type WorkspaceChange,
} from '@/api/team'
import { useToast } from '@/components/toast-context'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, Input, Label, PageHeader, Select } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { formatDate } from '@/lib/format'
import { canManageMembers } from '@/lib/roles'
import type { SSD } from '@/lib/ssd'

function problem(error: unknown): string | null {
  if (!error) return null
  if (isNetworkError(error)) return 'You are offline. Settings need a connection.'
  if (error instanceof ApiError) {
    const first = Object.values(error.details).flat()[0]
    return typeof first === 'string' ? first : error.message
  }
  return 'Something went wrong. Try again.'
}

function Section({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-3">
      <div>
        <h2 className="font-semibold text-ink">{title}</h2>
        {description && <p className="text-sm text-text-secondary">{description}</p>}
      </div>
      {children}
    </section>
  )
}

/** Settings (spec section 15): the workspace, members and roles, and AI usage. */
export function SettingsPage() {
  const { workspace, ssd, tables } = useWorkspace()
  const manager = canManageMembers(workspace.role)
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Settings" description={manager ? 'Your workspace, the people in it and what AI has cost.' : 'Your workspace and your access.'} />
      <WorkspaceSection manager={manager} />
      {manager ? (
        <>
          <MembersSection ssd={ssd} />
          <EmailSection />
          <UsageSection />
          {workspace.role === 'owner' && <DeleteSection />}
        </>
      ) : (
        <Section title="Your access">
          <Card className="p-4">
            <p>
              You are {ROLE_LABELS[workspace.role].toLowerCase() === 'admin' ? 'an' : 'a'} <strong>{ROLE_LABELS[workspace.role]}</strong>.{' '}
              {ROLE_HELP[workspace.role]}
            </p>
            <p className="mt-2 text-sm text-text-secondary">
              {workspace.table_access ? `You can see ${tables.map((t) => t.label).join(', ')}.` : 'You can see every table.'} Ask the owner
              if you need more.
            </p>
          </Card>
        </Section>
      )}
    </div>
  )
}

const CURRENCIES: [string, string][] = [
  ['NGN', 'Naira (₦)'],
  ['GHS', 'Cedi (GH₵)'],
  ['KES', 'Kenyan shilling (KSh)'],
  ['ZAR', 'Rand (R)'],
  ['XOF', 'CFA franc (CFA)'],
  ['USD', 'US dollar ($)'],
  ['GBP', 'Pound (£)'],
  ['EUR', 'Euro (€)'],
]

const ZONES = ['Africa/Lagos', 'Africa/Accra', 'Africa/Nairobi', 'Africa/Johannesburg', 'Africa/Cairo', 'Europe/London', 'America/New_York']

function WorkspaceSection({ manager }: { manager: boolean }) {
  const { workspace } = useWorkspace()
  const update = useUpdateWorkspace(workspace.id)
  const toast = useToast()
  const [name, setName] = useState(workspace.name)
  const [zone, setZone] = useState(workspace.timezone)
  const [currency, setCurrency] = useState(workspace.currency)
  const client = useQueryClient()
  const zones = ZONES.includes(workspace.timezone) ? ZONES : [workspace.timezone, ...ZONES]
  const currencies = CURRENCIES.some(([c]) => c === workspace.currency) ? CURRENCIES : [[workspace.currency, workspace.currency] as [string, string], ...CURRENCIES]
  const dirty = name.trim() !== workspace.name || zone !== workspace.timezone || currency !== workspace.currency

  function save(event: FormEvent) {
    event.preventDefault()
    const currencyChanged = currency !== workspace.currency
    update.mutate(
      { name: name.trim(), timezone: zone, ...(currencyChanged ? { currency: currency as WorkspaceChange['currency'] } : {}) },
      {
        onSuccess: () => {
          toast('Workspace saved')
          // Money fields now carry the new currency: reload the structure and everything shown with it.
          if (currencyChanged) void client.invalidateQueries({ predicate: (q) => q.queryKey.includes(workspace.id) })
        },
      },
    )
  }

  return (
    <Section title="Workspace">
      <Card className="p-4">
        <form onSubmit={save} className="grid gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="ws-name">Name</Label>
            <Input id="ws-name" value={name} disabled={!manager} maxLength={120} onChange={(e) => setName(e.target.value)} required />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="ws-zone">Time zone</Label>
            <Select id="ws-zone" value={zone} disabled={!manager} onChange={(e) => setZone(e.target.value)}>
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z.replace('_', ' ')}
                </option>
              ))}
            </Select>
            <p className="text-xs text-text-muted">"Today" and "this month" in reports and Ask follow this.</p>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="ws-currency">Currency</Label>
            <Select id="ws-currency" value={currency} disabled={!manager} onChange={(e) => setCurrency(e.target.value)}>
              {currencies.map(([code, label]) => (
                <option key={code} value={code}>
                  {label}
                </option>
              ))}
            </Select>
            <p className="text-xs text-text-muted">Changes the currency every amount is shown in. Amounts aren't converted.</p>
          </div>
          {manager && (
            <div className="flex items-center justify-end gap-3 sm:col-start-2">
              {problem(update.error) && (
                <p role="alert" className="text-sm text-danger">
                  {problem(update.error)}
                </p>
              )}
              <Button type="submit" disabled={!dirty || update.isPending}>
                {update.isPending && <Loader2 className="animate-spin" />} Save
              </Button>
            </div>
          )}
        </form>
      </Card>
    </Section>
  )
}

/** Every table, or a chosen few, for an editor or viewer (spec section 5). */
function TablePicker({
  ssd,
  value,
  onChange,
  idPrefix,
}: {
  ssd: SSD | null
  value: string[] | null
  onChange: (value: string[] | null) => void
  idPrefix: string
}) {
  const tables = ssd?.tables ?? []
  if (tables.length === 0) return <p className="text-sm text-text-secondary">Every table (tables can be chosen once your structure is ready).</p>
  const limited = value !== null
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-1 text-sm font-medium text-ink">Tables they can see</legend>
      <label className="flex items-center gap-2 text-sm">
        <input type="radio" name={`${idPrefix}-scope`} checked={!limited} onChange={() => onChange(null)} /> Every table
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="radio" name={`${idPrefix}-scope`} checked={limited} onChange={() => onChange(value ?? [tables[0].id])} /> Only some tables
      </label>
      {limited && (
        <div className="ml-6 flex flex-wrap gap-x-4 gap-y-2">
          {tables.map((t) => (
            <label key={t.id} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={value.includes(t.id)}
                onChange={(e) => onChange(e.target.checked ? [...value, t.id] : value.filter((id) => id !== t.id))}
              />
              {t.label}
            </label>
          ))}
        </div>
      )}
    </fieldset>
  )
}

function accessText(ssd: SSD | null, access: string[] | null): string {
  if (!access) return 'Every table'
  const labels = access.map((id) => ssd?.tables.find((t) => t.id === id)?.label ?? id)
  return labels.join(', ')
}

function MembersSection({ ssd }: { ssd: SSD | null }) {
  const { workspace } = useWorkspace()
  const members = useMembers(workspace.id)
  return (
    <Section title="Members and roles" description="Owners and admins see every table. Editors and viewers can be limited to some.">
      <InviteForm ssd={ssd} />
      {members.isPending ? (
        <p className="text-text-secondary">Loading members…</p>
      ) : members.error ? (
        <EmptyState title="We couldn't load the members">{problem(members.error)}</EmptyState>
      ) : (
        <>
          <ul className="flex flex-col gap-2" aria-label="Members">
            {members.data.members.map((m) => (
              <MemberRow key={m.id} member={m} ssd={ssd} />
            ))}
          </ul>
          {members.data.invitations.length > 0 && (
            <>
              <h3 className="mt-2 text-sm font-medium text-text-secondary">Waiting to join</h3>
              <ul className="flex flex-col gap-2" aria-label="Invitations">
                {members.data.invitations.map((i) => (
                  <InvitationRow key={i.id} invitation={i} ssd={ssd} />
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </Section>
  )
}

function InviteForm({ ssd }: { ssd: SSD | null }) {
  const { workspace } = useWorkspace()
  const invite = useInvite(workspace.id)
  const toast = useToast()
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<InviteRequest['role']>('editor')
  const [access, setAccess] = useState<string[] | null>(null)
  const limitable = role === 'editor' || role === 'viewer'

  function submit(event: FormEvent) {
    event.preventDefault()
    invite.mutate(
      { email: email.trim(), role, table_access: limitable ? access : null },
      {
        onSuccess: () => {
          toast(`Invitation sent to ${email.trim()}`)
          setEmail('')
          setAccess(null)
        },
      },
    )
  }

  return (
    <Card className="p-4">
      <form onSubmit={submit} className="flex flex-col gap-4">
        <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="invite-email">Invite by email</Label>
            <Input id="invite-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" required />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="invite-role">Role</Label>
            <Select id="invite-role" value={role} onChange={(e) => setRole(e.target.value as InviteRequest['role'])}>
              {workspace.role === 'owner' && <option value="admin">Admin</option>}
              <option value="editor">Editor</option>
              <option value="viewer">Viewer</option>
            </Select>
          </div>
        </div>
        <p className="text-sm text-text-secondary">{ROLE_HELP[role]}</p>
        {limitable && <TablePicker ssd={ssd} value={access} onChange={setAccess} idPrefix="invite" />}
        <div className="flex items-center justify-end gap-3">
          {problem(invite.error) && (
            <p role="alert" className="text-sm text-danger">
              {problem(invite.error)}
            </p>
          )}
          <Button type="submit" disabled={invite.isPending || (access !== null && access.length === 0)}>
            {invite.isPending ? <Loader2 className="animate-spin" /> : <UserPlus />} Send invitation
          </Button>
        </div>
      </form>
    </Card>
  )
}

function MemberRow({ member, ssd }: { member: Member; ssd: SSD | null }) {
  const { workspace } = useWorkspace()
  const change = useChangeMember(workspace.id)
  const remove = useRemoveMember(workspace.id)
  const [editing, setEditing] = useState(false)
  const [role, setRole] = useState(member.role)
  const [access, setAccess] = useState<string[] | null>(member.table_access)
  const fixed = member.role === 'owner' || member.is_you || (member.role === 'admin' && workspace.role !== 'owner')

  function save() {
    change.mutate(
      { member: member.id, change: { role: role === 'owner' ? undefined : role, table_access: role === 'editor' || role === 'viewer' ? access : null } },
      { onSuccess: () => setEditing(false) },
    )
  }

  return (
    <li>
      <Card className="flex flex-col gap-3 p-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <div className="min-w-0">
            <p className="font-medium text-ink">
              {member.name}
              {member.is_you && <span className="text-text-secondary"> (you)</span>}
            </p>
            <p className="truncate text-sm text-text-secondary">{member.email}</p>
          </div>
          <Badge tone={member.role === 'owner' ? 'gold' : 'primary'} className="ml-auto">
            {ROLE_LABELS[member.role]}
          </Badge>
          <span className="w-full text-sm text-text-secondary sm:w-auto">{accessText(ssd, member.table_access)}</span>
          {!fixed && !editing && (
            <Button variant="ghost" size="sm" onClick={() => setEditing(true)}>
              Change
            </Button>
          )}
        </div>
        {editing && (
          <div className="flex flex-col gap-3 border-t pt-3">
            <div className="flex flex-col gap-1.5 sm:max-w-xs">
              <Label htmlFor={`role-${member.id}`}>Role</Label>
              <Select id={`role-${member.id}`} value={role} onChange={(e) => setRole(e.target.value as Member['role'])}>
                {workspace.role === 'owner' && <option value="admin">Admin</option>}
                <option value="editor">Editor</option>
                <option value="viewer">Viewer</option>
              </Select>
            </div>
            {(role === 'editor' || role === 'viewer') && (
              <TablePicker ssd={ssd} value={access} onChange={setAccess} idPrefix={`member-${member.id}`} />
            )}
            {problem(change.error ?? remove.error) && (
              <p role="alert" className="text-sm text-danger">
                {problem(change.error ?? remove.error)}
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={save} disabled={change.isPending || (access !== null && access.length === 0)}>
                {change.isPending && <Loader2 className="animate-spin" />} Save
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="ml-auto text-danger"
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Remove ${member.name} from ${workspace.name}?`)) remove.mutate(member.id)
                }}
              >
                <Trash2 /> Remove
              </Button>
            </div>
          </div>
        )}
      </Card>
    </li>
  )
}

function InvitationRow({ invitation, ssd }: { invitation: Invitation; ssd: SSD | null }) {
  const { workspace } = useWorkspace()
  const revoke = useRevokeInvitation(workspace.id)
  return (
    <li>
      <Card className="flex flex-wrap items-center gap-x-3 gap-y-1 p-4">
        <Mail className="size-4 text-text-muted" aria-hidden="true" />
        <div className="min-w-0">
          <p className="truncate font-medium text-ink">{invitation.email}</p>
          <p className="text-sm text-text-secondary">
            {ROLE_LABELS[invitation.role]} · {accessText(ssd, invitation.table_access)} ·{' '}
            {invitation.expired ? 'Expired' : `Expires ${formatDate(invitation.expires_at.slice(0, 10))}`}
          </p>
        </div>
        {invitation.expired && <Badge tone="warning">Expired</Badge>}
        <Button variant="ghost" size="sm" className="ml-auto" disabled={revoke.isPending} onClick={() => revoke.mutate(invitation.id)}>
          Cancel invitation
        </Button>
      </Card>
    </li>
  )
}

function usd(value: string): string {
  const n = Number(value)
  return n < 0.01 && n > 0 ? '< $0.01' : `$${n.toFixed(2)}`
}

/** AI cost (spec section 15): this month's calls and spend, today's Ask and build quotas. */
function UsageSection() {
  const { workspace } = useWorkspace()
  const usage = useAIUsage(workspace.id)
  return (
    <Section title="AI usage" description="What the AI features have used, and how much of today's allowance is left.">
      {usage.isPending ? (
        <p className="text-text-secondary">Loading usage…</p>
      ) : usage.error ? (
        <EmptyState title="We couldn't load AI usage">{problem(usage.error)}</EmptyState>
      ) : (
        <Card className="flex flex-col gap-4 p-4">
          <div className="grid gap-4 sm:grid-cols-3">
            <div>
              <p className="text-sm text-text-secondary">This month</p>
              <p className="text-2xl font-semibold tabular text-ink">{usd(usage.data.month_cost_usd)}</p>
            </div>
            <div>
              <p className="text-sm text-text-secondary">Questions asked today</p>
              <p className="text-2xl font-semibold tabular text-ink">
                {usage.data.ask_today} <span className="text-base font-normal text-text-secondary">of {usage.data.ask_per_day}</span>
              </p>
            </div>
            <div>
              <p className="text-sm text-text-secondary">Spent so far, of the {usd(usage.data.budget_usd)} budget</p>
              <p className="text-2xl font-semibold tabular text-ink">{usd(usage.data.total_cost_usd)}</p>
            </div>
          </div>
          {usage.data.this_month.length > 0 ? (
            <table className="w-full text-sm">
              <caption className="sr-only">AI use this month by feature</caption>
              <thead>
                <tr className="border-b text-left text-text-secondary">
                  <th className="py-2 font-medium">Feature</th>
                  <th className="py-2 text-right font-medium">Calls</th>
                  <th className="py-2 text-right font-medium">Cost</th>
                </tr>
              </thead>
              <tbody>
                {usage.data.this_month.map((line) => (
                  <tr key={line.purpose} className="border-b last:border-0">
                    <td className="py-2">{line.label}</td>
                    <td className="py-2 text-right tabular">{line.calls.toLocaleString('en-NG')}</td>
                    <td className="py-2 text-right tabular">{usd(line.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-sm text-text-secondary">No AI use yet this month.</p>
          )}
        </Card>
      )}
    </Section>
  )
}

/** The owner deletes the business: hidden at once, restorable for 30 days, then removed. */
function DeleteSection() {
  const { workspace } = useWorkspace()
  const remove = useDeleteWorkspace(workspace.id)
  const navigate = useNavigate()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const matches = typed.trim().replace(/\s+/g, ' ').toLowerCase() === workspace.name.trim().replace(/\s+/g, ' ').toLowerCase()

  function submit(event: FormEvent) {
    event.preventDefault()
    remove.mutate(typed, {
      onSuccess: () => {
        toast(`${workspace.name} deleted. You can restore it for 30 days.`)
        void navigate('/', { replace: true })
      },
    })
  }

  return (
    <Section title="Delete business" description="Only the owner can do this.">
      <Card className="border-danger/40 p-4">
        <p className="text-sm">
          Deleting <strong>{workspace.name}</strong> hides it from everyone at once. For 30 days you can restore it from the list of your
          businesses. After that its records, files, reports and Activity are removed for good.
        </p>
        {open ? (
          <form onSubmit={submit} className="mt-4 flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="delete-confirm">Type the business name to confirm</Label>
              <Input id="delete-confirm" value={typed} autoComplete="off" placeholder={workspace.name} onChange={(e) => setTyped(e.target.value)} />
            </div>
            {problem(remove.error) && (
              <p role="alert" className="text-sm text-danger">
                {problem(remove.error)}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="destructive" disabled={!matches || remove.isPending}>
                {remove.isPending && <Loader2 className="animate-spin" />} Delete business
              </Button>
            </div>
          </form>
        ) : (
          <div className="mt-4 flex justify-end">
            <Button type="button" variant="outline" className="text-danger" onClick={() => setOpen(true)}>
              <Trash2 aria-hidden="true" /> Delete business
            </Button>
          </div>
        )}
      </Card>
    </Section>
  )
}

/** The Monday email with last week's numbers (owners and admins). */
function EmailSection() {
  const { workspace } = useWorkspace()
  const mine = useMySettings(workspace.id)
  const update = useUpdateMySettings(workspace.id)
  if (!mine.data?.digest_available) return null
  return (
    <Section title="Email">
      <Card className="p-4">
        <label className="flex items-start gap-3">
          <input
            type="checkbox"
            className="mt-1 size-4"
            checked={mine.data.weekly_digest}
            disabled={update.isPending}
            onChange={(e) => update.mutate({ weekly_digest: e.target.checked })}
          />
          <span>
            <span className="font-medium">Weekly digest</span>
            <span className="block text-sm text-text-secondary">
              Every Monday morning: last week's sales against the week before, unusual days, who owes you, what's running low and
              suggestions waiting for you.
            </span>
          </span>
        </label>
      </Card>
    </Section>
  )
}
