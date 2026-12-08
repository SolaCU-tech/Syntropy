import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

import { STEP_LABELS, STEPS } from './labels'

/** "Step 2 of 4" with a bar; onboarding can stop and resume at any step (spec section 16). */
export function SetupProgress({ step }: { step: (typeof STEPS)[number] }) {
  const index = STEPS.indexOf(step)
  return (
    <div className="mb-6">
      <p className="mb-2 text-sm text-text-secondary">
        Step {index + 1} of {STEPS.length}: <span className="font-medium text-ink">{STEP_LABELS[step]}</span>
      </p>
      <div
        className="flex gap-1"
        role="progressbar"
        aria-label="Setup progress"
        aria-valuemin={1}
        aria-valuemax={STEPS.length}
        aria-valuenow={index + 1}
      >
        {STEPS.map((s, i) => (
          <span key={s} className={cn('h-1.5 flex-1 rounded-full', i <= index ? 'bg-primary' : 'bg-border')} />
        ))}
      </div>
    </div>
  )
}

/** A tappable chip used for business type, size and quick facts. */
export function Chip({ selected, onClick, children }: { selected: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      className={cn(
        'h-11 rounded-full border px-4 text-sm font-medium transition-colors sm:h-9',
        selected ? 'border-primary bg-primary text-primary-foreground' : 'bg-surface text-ink hover:bg-secondary',
      )}
    >
      {children}
    </button>
  )
}
