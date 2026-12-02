import type { ReactNode } from 'react'

/** The navy full-page frame shared by sign-in, sign-up and the account emails' landing pages. */
export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-dvh items-center justify-center bg-brand px-4 py-8">
      <div className="w-full max-w-sm rounded-xl bg-surface p-8 shadow-md">
        <p className="text-2xl font-semibold text-ink">Syntropy</p>
        <span className="mt-2 block h-0.5 w-10 rounded-full bg-gold" aria-hidden="true" />
        <h1 className="mt-4 mb-6 text-text-secondary">{title}</h1>
        {children}
      </div>
    </div>
  )
}

export function FormError({ messages }: { messages: (string | null | undefined)[] }) {
  const shown = messages.filter(Boolean)
  if (shown.length === 0) return null
  return (
    <div role="alert" className="text-sm text-danger">
      {shown.map((m) => (
        <p key={m}>{m}</p>
      ))}
    </div>
  )
}
