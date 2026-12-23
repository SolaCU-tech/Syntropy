import { Camera, Loader2, Upload } from 'lucide-react'
import { useRef, useState, type DragEvent } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'

import {
  errorMessage,
  isActive,
  useLatestJob,
  useOnboarding,
  useSourceFiles,
  useStartGeneration,
  useUpdateOnboarding,
  useUpload,
  type BusinessProfile,
} from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Badge, Card, EmptyState, Label, Textarea } from '@/components/ui/field'
import { useToast } from '@/components/toast-context'
import { useWorkspace } from '@/features/workspace/context'
import { cn } from '@/lib/utils'

import { useLedgers } from '@/api/ledgers'
import { AddLedgerButton } from '@/features/imports/ImportsPage'

import { FileCard } from './FileCard'
import { BUSINESS_TYPES, canSetUp, DESCRIBE_PROMPTS, plural, QUICK_FACTS, SIZES, STEPS } from './labels'
import { Chip, SetupProgress } from './Progress'

type WizardStep = 'describe' | 'records' | 'review'
export const MIN_DESCRIPTION = 20

/** Onboarding steps 3 to 5 (spec section 16). Resumes at the step saved on the profile. */
export function SetupWizard() {
  const { workspace } = useWorkspace()
  const profile = useOnboarding(workspace.id)
  const job = useLatestJob(workspace.id, { poll: false })
  const base = `/w/${workspace.slug}`
  const [params] = useSearchParams()
  const again = params.get('again') === '1'

  if (!canSetUp(workspace.role)) {
    return <EmptyState title="Only the owner can set this up">Ask the owner of {workspace.name} to finish setting up the workspace.</EmptyState>
  }
  if (profile.isPending || job.isPending) return <Spinner />
  if (profile.error) return <EmptyState title="We couldn't load your setup">{errorMessage(profile.error)}</EmptyState>
  if (isActive(job.data)) return <Navigate to={`${base}/building`} replace />
  // "Start again" from the review: back to the first step, to build a fresh design.
  if (job.data?.status === 'ready' && !again) return <Navigate to={`${base}/review`} replace />
  return <Wizard ws={workspace.id} profile={profile.data} again={again} />
}

function Spinner() {
  return (
    <div className="flex items-center gap-2 py-12 text-text-secondary">
      <Loader2 className="size-4 animate-spin" aria-hidden="true" /> Loading…
    </div>
  )
}

function initialStep(step: BusinessProfile['step']): WizardStep {
  return step === 'records' || step === 'review' ? step : step === 'generating' || step === 'done' ? 'review' : 'describe'
}

function Wizard({ ws, profile, again = false }: { ws: string; profile: BusinessProfile; again?: boolean }) {
  const [step, setStep] = useState<WizardStep>(() => (again ? 'describe' : initialStep(profile.step)))
  const save = useUpdateOnboarding(ws)
  const toast = useToast()

  const go = (next: WizardStep, extra: Parameters<typeof save.mutate>[0] = {}) =>
    save.mutate({ ...extra, step: next }, { onSuccess: () => setStep(next), onError: (e) => toast(errorMessage(e)) })

  return (
    <div className="mx-auto max-w-2xl">
      <SetupProgress step={step as (typeof STEPS)[number]} />
      {step === 'describe' && <Describe profile={profile} saving={save.isPending} onNext={(body) => go('records', body)} />}
      {step === 'records' && (
        <Records ws={ws} profile={profile} saving={save.isPending} onBack={() => go('describe')} onNext={(noFiles) => go('review', { no_files: noFiles })} />
      )}
      {step === 'review' && <ReviewAndStart ws={ws} profile={profile} onBack={(to) => go(to)} />}
    </div>
  )
}

function Describe({
  profile,
  saving,
  onNext,
}: {
  profile: BusinessProfile
  saving: boolean
  onNext: (body: { description: string; quick_facts: string[] }) => void
}) {
  const [text, setText] = useState(profile.description ?? '')
  const [facts, setFacts] = useState<string[]>(profile.quick_facts ?? [])
  const toggle = (fact: string) => setFacts((f) => (f.includes(fact) ? f.filter((x) => x !== fact) : [...f, fact]))

  return (
    <Card className="p-6">
      <h1 className="text-2xl font-semibold tracking-tight">Describe your business</h1>
      <p className="mt-1 text-text-secondary">This helps Syntropy understand your records. A few sentences is enough.</p>
      <div className="mt-6 flex flex-col gap-2">
        <Label htmlFor="description">In your own words</Label>
        <ul className="mb-1 flex flex-wrap gap-x-4 gap-y-1 text-sm text-text-secondary">
          {DESCRIBE_PROMPTS.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
        <Textarea
          id="description"
          rows={6}
          maxLength={4000}
          value={text}
          placeholder="For example: I sell fabrics and ready-made clothes from my shop in Yaba. Most customers are regulars and some pay later."
          onChange={(e) => setText(e.target.value)}
        />
      </div>
      <fieldset className="mt-6">
        <legend className="mb-2 text-sm font-medium">Tap any that are true</legend>
        <div className="flex flex-wrap gap-2">
          {QUICK_FACTS.map((fact) => (
            <Chip key={fact} selected={facts.includes(fact)} onClick={() => toggle(fact)}>
              {fact}
            </Chip>
          ))}
        </div>
      </fieldset>
      <div className="mt-6 flex justify-end">
        <Button size="lg" disabled={saving} onClick={() => onNext({ description: text.trim(), quick_facts: facts })}>
          Continue
        </Button>
      </div>
    </Card>
  )
}

function Records({
  ws,
  profile,
  saving,
  onBack,
  onNext,
}: {
  ws: string
  profile: BusinessProfile
  saving: boolean
  onBack: () => void
  onNext: (noFiles: boolean) => void
}) {
  const files = useSourceFiles(ws)
  const upload = useUpload(ws)
  const toast = useToast()
  const input = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [uploading, setUploading] = useState(0)

  const add = async (list: FileList | null) => {
    if (!list) return
    for (const file of Array.from(list)) {
      setUploading((n) => n + 1)
      try {
        await upload.mutateAsync(file)
      } catch (error) {
        toast(`${file.name}: ${errorMessage(error)}`)
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }
  const drop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    void add(event.dataTransfer.files)
  }

  const ready = (files.data ?? []).filter((f) => f.status === 'ready' && f.sheets.some((s) => s.included))
  const describedEnough = (profile.description ?? '').trim().length >= MIN_DESCRIPTION

  return (
    <div className="flex flex-col gap-4">
      <Card className="p-6">
        <h1 className="text-2xl font-semibold tracking-tight">Add your records</h1>
        <p className="mt-1 text-text-secondary">
          Spreadsheets you already keep, such as sales, customers or stock. CSV and Excel (.xlsx) files, up to 10 MB each.
        </p>
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={drop}
          className={cn(
            'mt-6 flex flex-col items-center gap-3 rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors',
            dragging ? 'border-primary bg-secondary' : 'border-border',
          )}
        >
          <Upload className="size-8 text-text-muted" aria-hidden="true" />
          <p className="text-text-secondary">Drag files here, or</p>
          <Button variant="outline" onClick={() => input.current?.click()} disabled={uploading > 0}>
            {uploading > 0 ? <Loader2 className="animate-spin" /> : null}
            {uploading > 0 ? 'Adding…' : 'Choose files'}
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            data-testid="file-input"
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(e) => {
              void add(e.target.files)
              e.target.value = ''
            }}
          />
        </div>
      </Card>

      {(files.data ?? []).map((file) => (
        <FileCard key={file.id} ws={ws} file={file} />
      ))}

      <LedgerPhotos ws={ws} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button variant="ghost" onClick={onBack} disabled={saving}>
          Back
        </Button>
        <div className="flex flex-wrap gap-2">
          {ready.length === 0 && (
            <Button
              variant="outline"
              disabled={saving || !describedEnough}
              title={describedEnough ? undefined : 'Describe your business first so we have something to build from.'}
              onClick={() => onNext(true)}
            >
              I don't have files yet
            </Button>
          )}
          <Button size="lg" disabled={saving || ready.length === 0 || uploading > 0} onClick={() => onNext(false)}>
            Continue
          </Button>
        </div>
      </div>
      {ready.length === 0 && !describedEnough && (
        <p className="text-right text-sm text-text-secondary">
          No files? Go back and describe your business in a sentence or two, and we'll build empty tables for you.
        </p>
      )}
    </div>
  )
}

/** Photos of paper ledger pages: each is read, checked by the owner, then used as a file. */
function LedgerPhotos({ ws }: { ws: string }) {
  const { workspace } = useWorkspace()
  const pages = useLedgers(ws)
  // Photos not yet sent on, grouped by the batch they were added in.
  const groups = new Map<string, NonNullable<typeof pages.data>>()
  for (const p of pages.data ?? []) {
    if (p.status === 'saved') continue
    const key = p.batch ?? p.id
    groups.set(key, [...(groups.get(key) ?? []), p])
  }
  const batches = [...groups.entries()]
  return (
    <Card className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Camera className="size-5 shrink-0 text-text-secondary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">Photo of a paper ledger</p>
          <p className="text-sm text-text-secondary">One photo per page. Add several, or a folder of them. You check each page before it's used.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <AddLedgerButton label="Add photos" />
        </div>
      </div>
      {batches.length > 0 && (
        <ul className="flex flex-col divide-y border-t">
          {batches.map(([key, pages]) => {
            const reading = pages.filter((p) => p.status === 'reading').length
            const to = pages[0].batch ? `/w/${workspace.slug}/imports/photos/${pages[0].batch}` : `/w/${workspace.slug}/imports/ledgers/${pages[0].id}`
            return (
              <li key={key} className="flex flex-wrap items-center gap-3 pt-3">
                <span className="min-w-0 flex-1 truncate">
                  {pages.length === 1 ? pages[0].name || 'Ledger page' : `${pages.length} ledger photos`}
                </span>
                {reading > 0 && <Badge tone="primary">Reading {reading}</Badge>}
                <Link to={to} className="text-sm font-medium text-primary hover:underline">
                  Review photos
                </Link>
              </li>
            )
          })}
        </ul>
      )}
    </Card>
  )
}

function ReviewAndStart({ ws, profile, onBack }: { ws: string; profile: BusinessProfile; onBack: (to: WizardStep) => void }) {
  const files = useSourceFiles(ws)
  const save = useUpdateOnboarding(ws)
  const start = useStartGeneration(ws)
  const navigate = useNavigate()
  const { workspace } = useWorkspace()
  const [agreed, setAgreed] = useState(profile.consent_given)
  const [problem, setProblem] = useState('')
  const included = (files.data ?? []).filter((f) => f.status === 'ready' && f.sheets.some((s) => s.included))
  const busy = save.isPending || start.isPending
  const type = BUSINESS_TYPES.find((t) => t.value === profile.business_type)?.label
  const size = SIZES.find((s) => s.value === profile.size)?.label

  const build = async () => {
    setProblem('')
    try {
      if (!profile.consent_given) await save.mutateAsync({ consent: true })
      await start.mutateAsync()
      navigate(`/w/${workspace.slug}/building`)
    } catch (error) {
      setProblem(errorMessage(error))
    }
  }

  return (
    <Card className="p-6">
      <h1 className="text-2xl font-semibold tracking-tight">Ready to build your workspace</h1>
      <dl className="mt-6 grid gap-4 sm:grid-cols-[10rem_1fr]">
        <dt className="text-sm text-text-secondary">Business</dt>
        <dd>
          {profile.business_name}
          {type && ` · ${type}`}
          {size && ` · ${size}`} · {profile.currency}
        </dd>
        <dt className="text-sm text-text-secondary">Description</dt>
        <dd>
          {profile.description ? <span className="whitespace-pre-line">{profile.description}</span> : <span className="text-text-muted">None</span>}
          {(profile.quick_facts ?? []).length > 0 && <span className="mt-1 block text-sm text-text-secondary">{profile.quick_facts!.join(' · ')}</span>}
          <button className="mt-1 block text-sm text-primary underline-offset-4 hover:underline" onClick={() => onBack('describe')}>
            Change
          </button>
        </dd>
        <dt className="text-sm text-text-secondary">Files</dt>
        <dd>
          {included.length > 0 ? (
            <ul>
              {included.map((f) => (
                <li key={f.id}>
                  {f.name}{' '}
                  <span className="text-sm text-text-secondary">
                    ({plural(f.sheets.filter((s) => s.included).reduce((n, s) => n + s.row_count, 0), 'row')})
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <span className="text-text-secondary">No files. We'll build empty tables from your description.</span>
          )}
          <button className="mt-1 block text-sm text-primary underline-offset-4 hover:underline" onClick={() => onBack('records')}>
            Change
          </button>
        </dd>
      </dl>

      <div className="mt-6 rounded-md border border-ai/30 bg-ai-soft p-4 text-sm">
        <p className="font-medium">What we send to our AI service</p>
        <p className="mt-1 text-text-secondary">
          To design your tables, Syntropy sends your description, your column names, a few counts about each column and a
          handful of sample rows to our AI provider. It never sends your whole files. Your files stay in private storage that
          only Syntropy can read. We handle your data under the Nigeria Data Protection Act 2023.
        </p>
        <label className="mt-3 flex min-h-11 items-center gap-2 font-medium sm:min-h-0">
          <input type="checkbox" className="size-4 accent-primary" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
          I agree to this
        </label>
      </div>

      {problem && (
        <p role="alert" className="mt-4 text-sm text-danger">
          {problem}
        </p>
      )}
      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <Button variant="ghost" onClick={() => onBack('records')} disabled={busy}>
          Back
        </Button>
        <Button size="lg" disabled={!agreed || busy} onClick={() => void build()}>
          {busy && <Loader2 className="animate-spin" />}
          Build my workspace
        </Button>
      </div>
    </Card>
  )
}
