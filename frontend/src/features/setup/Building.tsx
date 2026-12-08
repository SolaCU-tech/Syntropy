import { CheckCircle2, CircleAlert, Circle, Loader2 } from 'lucide-react'
import { Link, Navigate } from 'react-router'

import { errorMessage, isActive, useLatestJob, useRetryGeneration, type GenerationJob, type Stage } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card, EmptyState } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'
import { cn } from '@/lib/utils'

/** The generation screen: five stages with live messages (spec section 17). */
export function Building() {
  const { workspace } = useWorkspace()
  const job = useLatestJob(workspace.id)
  const retry = useRetryGeneration(workspace.id)
  const base = `/w/${workspace.slug}`

  if (job.isPending) {
    return (
      <div className="flex items-center gap-2 py-12 text-text-secondary">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" /> Loading…
      </div>
    )
  }
  if (job.error) return <EmptyState title="We couldn't load your build">{errorMessage(job.error)}</EmptyState>
  if (!job.data) return <Navigate to={`${base}/setup`} replace />

  const current = job.data
  const done = current.stages.filter((s) => s.state === 'done').length
  return (
    <div className="mx-auto max-w-xl">
      <h1 className="text-2xl font-semibold tracking-tight">
        {current.status === 'ready'
          ? 'Your workspace is ready for review'
          : current.status === 'needs_info'
            ? 'We need a bit more information'
            : current.status === 'failed'
              ? 'Something stopped the build'
              : 'Building your workspace'}
      </h1>
      {isActive(current) && <p className="mt-1 text-text-secondary">You can leave this page; we'll let you know when it's ready.</p>}

      <DotsToGrid progress={done / current.stages.length} running={isActive(current)} />

      <Card className="p-4">
        <ol className="flex flex-col gap-1" aria-live="polite">
          {current.stages.map((stage) => (
            <StageRow key={stage.key} stage={stage} />
          ))}
        </ol>
      </Card>

      <Outcome job={current} base={base} retrying={retry.isPending} onRetry={() => retry.mutate(current.id)} retryError={retry.error} />
    </div>
  )
}

function StageRow({ stage }: { stage: Stage }) {
  const Icon = stage.state === 'done' ? CheckCircle2 : stage.state === 'failed' ? CircleAlert : stage.state === 'running' ? Loader2 : Circle
  return (
    <li className="flex items-start gap-3 rounded-md px-2 py-2">
      <Icon
        aria-hidden="true"
        className={cn(
          'mt-0.5 size-5 shrink-0',
          stage.state === 'done' && 'text-success',
          stage.state === 'failed' && 'text-warning-text',
          stage.state === 'running' && 'text-ai motion-safe:animate-spin',
          stage.state === 'waiting' && 'text-border',
        )}
      />
      <div className="min-w-0">
        <p className={cn('font-medium', stage.state === 'waiting' && 'text-text-secondary')}>
          {stage.label}
          <span className="sr-only">
            {' '}
            ({stage.state === 'done' ? 'done' : stage.state === 'failed' ? 'stopped' : stage.state === 'running' ? 'in progress' : 'waiting'})
          </span>
        </p>
        {stage.message && <p className="text-sm text-text-secondary">{stage.message}</p>}
      </div>
    </li>
  )
}

function Outcome({
  job,
  base,
  retrying,
  onRetry,
  retryError,
}: {
  job: GenerationJob
  base: string
  retrying: boolean
  onRetry: () => void
  retryError: unknown
}) {
  if (job.status === 'ready') {
    return (
      <div className="mt-6 flex flex-col items-start gap-3">
        <p>{job.must_decide ? `${job.must_decide} thing${job.must_decide === 1 ? ' needs' : 's need'} your decision before you start.` : 'Nothing needs your decision.'}</p>
        <Button asChild size="lg">
          <Link to={`${base}/review`}>Review your workspace</Link>
        </Button>
      </div>
    )
  }
  if (job.status === 'needs_info') {
    return (
      <div className="mt-6 flex flex-col items-start gap-3">
        <p className="text-text-secondary">{job.error_message || "We couldn't work out a clear design from what we have."}</p>
        <p className="text-text-secondary">Tell us a little more about how your business works, then try again.</p>
        <div className="flex flex-wrap gap-2">
          <Button asChild size="lg">
            <Link to={`${base}/setup`}>Add more detail</Link>
          </Button>
          <Button variant="outline" size="lg" disabled={retrying} onClick={onRetry}>
            Try again
          </Button>
        </div>
      </div>
    )
  }
  if (job.status === 'failed') {
    return (
      <div className="mt-6 flex flex-col items-start gap-3">
        <p className="text-text-secondary">{job.error_message || 'Something went wrong.'}</p>
        {retryError ? (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(retryError)}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button size="lg" disabled={retrying} onClick={onRetry}>
            {retrying && <Loader2 className="animate-spin" />}
            Try again
          </Button>
          <Button asChild variant="ghost" size="lg">
            <Link to={`${base}/setup`}>Back to your setup</Link>
          </Button>
        </div>
      </div>
    )
  }
  return null
}

const DOTS = 24

/**
 * Scattered dots settle into a grid as the stages finish: your records becoming tables. The
 * movement stops for people who prefer reduced motion; the grid still fills in.
 */
function DotsToGrid({ progress, running }: { progress: number; running: boolean }) {
  return (
    <div className="my-6 grid grid-cols-8 gap-2" aria-hidden="true">
      {Array.from({ length: DOTS }, (_, i) => {
        const settled = i / DOTS < progress
        const offset = ((i * 37) % 11) - 5
        return (
          <span
            key={i}
            style={settled ? undefined : { transform: `translate(${offset}px, ${((i * 53) % 9) - 4}px)` }}
            className={cn(
              'h-3 transition-all duration-700 motion-reduce:transition-none',
              settled ? 'rounded-sm bg-primary' : 'mx-auto w-3 rounded-full bg-ai/40',
              !settled && running && 'motion-safe:animate-pulse',
            )}
          />
        )
      })}
    </div>
  )
}
