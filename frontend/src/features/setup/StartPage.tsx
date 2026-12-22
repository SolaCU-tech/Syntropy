import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'

import { errorMessage, useStartOnboarding, type OnboardingStart } from '@/api/setup'
import { Button } from '@/components/ui/button'
import { Card, Input, Label, Select } from '@/components/ui/field'
import { useAuth } from '@/features/auth/auth-context'
import { RecentlyDeleted } from '@/features/settings/RecentlyDeleted'

import { BUSINESS_TYPES, CURRENCIES, SIZES } from './labels'
import { Chip, SetupProgress } from './Progress'

/** Onboarding step 2: name the business. This creates the organization and workspace. */
export function StartPage() {
  const navigate = useNavigate()
  const { user, logout } = useAuth()
  const start = useStartOnboarding()
  const [name, setName] = useState('')
  const [type, setType] = useState<OnboardingStart['business_type'] | ''>('')
  const [size, setSize] = useState<string>('')
  const [currency, setCurrency] = useState('NGN')
  const [problem, setProblem] = useState('')

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim()) return setProblem('Give your business a name.')
    if (!type) return setProblem('Pick the kind of business closest to yours.')
    setProblem('')
    start.mutate(
      { business_name: name.trim(), business_type: type, size: size as OnboardingStart['size'], currency },
      {
        onSuccess: (result) => navigate(`/w/${result.workspace.slug}/setup`, { replace: true }),
        onError: (error) => setProblem(errorMessage(error)),
      },
    )
  }

  return (
    <div className="min-h-dvh bg-canvas px-4 py-10">
      <div className="mx-auto max-w-xl">
        {/* This page has no app shell, so it needs its own way out: signed-in people can't open /login. */}
        <div className="mb-6 flex items-center justify-between gap-4">
          <p className="text-lg font-semibold text-primary">Syntropy</p>
          <div className="flex min-w-0 items-center gap-2">
            {user && <span className="truncate text-sm text-text-secondary">{user.email || user.username}</span>}
            <Button variant="ghost" size="sm" onClick={() => void logout()}>
              Sign out
            </Button>
          </div>
        </div>
        <SetupProgress step="business" />
        <Card className="p-6">
          <h1 className="text-2xl font-semibold tracking-tight">Tell us about your business</h1>
          <p className="mt-1 text-text-secondary">This sets up your workspace. You can change it later.</p>
          <form className="mt-6 flex flex-col gap-6" onSubmit={submit} noValidate>
            <div className="flex flex-col gap-2">
              <Label htmlFor="business-name">Business name</Label>
              <Input id="business-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} autoFocus />
            </div>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-2 text-sm font-medium">What kind of business is it?</legend>
              <div className="flex flex-wrap gap-2">
                {BUSINESS_TYPES.map((t) => (
                  <Chip key={t.value} selected={type === t.value} onClick={() => setType(t.value)}>
                    {t.label}
                  </Chip>
                ))}
              </div>
            </fieldset>
            <fieldset className="flex flex-col gap-2">
              <legend className="mb-2 text-sm font-medium">
                How many people work in it? <span className="font-normal text-text-secondary">(optional)</span>
              </legend>
              <div className="flex flex-wrap gap-2">
                {SIZES.map((s) => (
                  <Chip key={s.value} selected={size === s.value} onClick={() => setSize(size === s.value ? '' : s.value)}>
                    {s.label}
                  </Chip>
                ))}
              </div>
            </fieldset>
            <div className="flex flex-col gap-2">
              <Label htmlFor="currency">Currency</Label>
              <Select id="currency" value={currency} onChange={(e) => setCurrency(e.target.value)}>
                {CURRENCIES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </Select>
            </div>
            {problem && (
              <p role="alert" className="text-sm text-danger">
                {problem}
              </p>
            )}
            <Button type="submit" size="lg" disabled={start.isPending}>
              {start.isPending ? 'Setting up…' : 'Continue'}
            </Button>
          </form>
        </Card>
        <RecentlyDeleted className="mt-6" />
      </div>
    </div>
  )
}
