import { ArrowRight, Sparkles } from 'lucide-react'
import { Link } from 'react-router'

import { isActive, useLatestJob } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/field'
import { useWorkspace } from '@/features/workspace/context'

import { canSetUp } from './labels'

/** Shown where a workspace has no structure yet: points at the next setup step. */
export function SetupCard() {
  const { workspace } = useWorkspace()
  const owner = canSetUp(workspace.role)
  const job = useLatestJob(workspace.id, { poll: false })
  const base = `/w/${workspace.slug}`

  let title = 'Set up your workspace'
  let body = 'Describe your business and add the spreadsheets you already keep. Syntropy organises them into tables for you.'
  let to = `${base}/setup`
  let action = 'Continue setting up'
  if (isActive(job.data)) {
    title = 'Building your workspace'
    body = "We're organising your records. We'll let you know when it's ready."
    to = `${base}/building`
    action = 'See progress'
  } else if (job.data?.status === 'ready') {
    title = 'Your workspace is ready for review'
    body = job.data.must_decide
      ? `${job.data.must_decide} thing${job.data.must_decide === 1 ? ' needs' : 's need'} your decision.`
      : 'Check how we organised your records.'
    to = `${base}/review`
    action = 'Review your workspace'
  } else if (job.data?.status === 'failed' || job.data?.status === 'needs_info') {
    title = 'Your last build stopped'
    body = 'See what happened and try again.'
    to = `${base}/building`
    action = 'See what happened'
  }

  return (
    <Card className="flex flex-col items-start gap-3 p-6">
      <Sparkles className="size-6 text-ai" aria-hidden="true" />
      <h2 className="text-lg font-semibold">{owner ? title : 'This workspace is still being set up'}</h2>
      <p className="text-text-secondary">{owner ? body : `The owner of ${workspace.name} is setting it up. Check back soon.`}</p>
      {owner && (
        <Button asChild>
          <Link to={to}>
            {action} <ArrowRight />
          </Link>
        </Button>
      )}
    </Card>
  )
}
