import { CheckCircle2, Loader2, MailCheck } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'

import { allauth, errorsFor, isPending, type AllauthResponse } from '@/api/allauth'
import { isNetworkError } from '@/api/client'
import { keys } from '@/api/hooks'
import { Button } from '@/components/ui/button'
import { Input, Label } from '@/components/ui/field'
import { useQueryClient } from '@tanstack/react-query'

import { useAuth } from './auth-context'
import { AuthCard, FormError } from './AuthCard'
import { GoogleButton } from './GoogleButton'

const OFFLINE = 'You are offline. This needs a connection.'
const linkClass = 'font-medium text-primary underline-offset-4 hover:underline'

function FieldErrors({ messages, id }: { messages: string[]; id: string }) {
  if (messages.length === 0) return null
  return (
    <p id={id} className="text-sm text-danger">
      {messages.join(' ')}
    </p>
  )
}

/** Step 1 of onboarding (spec section 16): name, email and password, then verify the email. */
export function SignupPage() {
  const { user } = useAuth()
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [result, setResult] = useState<AllauthResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [sentTo, setSentTo] = useState<string | null>(null)

  if (user) return <Navigate to="/" replace />
  if (sentTo) return <CheckYourEmail email={sentTo} />

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await allauth.signup(email.trim(), password, name.trim())
      setResult(response)
      if (isPending(response, 'verify_email') || response.status === 200) setSentTo(email.trim())
      else if (!response.errors?.length) setError('Something went wrong. Try again.')
    } catch (err) {
      setError(isNetworkError(err) ? OFFLINE : 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const emailErrors = errorsFor(result, 'email')
  const passwordErrors = errorsFor(result, 'password')
  const nameErrors = errorsFor(result, 'first_name')
  return (
    <AuthCard title="Create your account. It takes a minute.">
      <GoogleButton />
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="name">Your name</Label>
          <Input
            id="name"
            autoComplete="given-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            aria-invalid={nameErrors.length > 0 || undefined}
            aria-describedby={nameErrors.length ? 'name-errors' : undefined}
          />
          <FieldErrors id="name-errors" messages={nameErrors} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="email">Email</Label>
          <Input
            id="email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            aria-invalid={emailErrors.length > 0 || undefined}
            aria-describedby={emailErrors.length ? 'email-errors' : undefined}
          />
          <FieldErrors id="email-errors" messages={emailErrors} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="password">Password</Label>
          <Input
            id="password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            aria-invalid={passwordErrors.length > 0 || undefined}
            aria-describedby="password-hint"
          />
          <p id="password-hint" className={passwordErrors.length ? 'text-sm text-danger' : 'text-xs text-text-muted'}>
            {passwordErrors.length ? passwordErrors.join(' ') : 'At least 8 characters. Avoid common words.'}
          </p>
        </div>
        <FormError messages={[error, ...errorsFor(result)]} />
        <Button type="submit" size="lg" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} Create account
        </Button>
        <p className="text-center text-sm text-text-secondary">
          Already have an account?{' '}
          <Link to="/login" className={linkClass}>
            Sign in
          </Link>
        </p>
      </form>
    </AuthCard>
  )
}

function CheckYourEmail({ email }: { email: string }) {
  const [note, setNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function resend() {
    setBusy(true)
    try {
      const response = await allauth.resendVerification()
      setNote(
        response.status === 200
          ? 'Sent again. It can take a minute to arrive.'
          : response.status === 429
            ? 'Please wait a minute before asking again.'
            : 'We couldn’t send it again from here. Try signing in, and we’ll remind you.',
      )
    } catch (err) {
      setNote(isNetworkError(err) ? OFFLINE : 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthCard title="Check your email">
      <div className="flex flex-col gap-4 text-sm text-text-secondary">
        <MailCheck className="size-10 text-primary" aria-hidden="true" />
        <p>
          We sent a link to <strong className="text-ink">{email}</strong>. Open it on this phone or computer to confirm
          your email, and you’re in.
        </p>
        <p>Can’t see it? Check your spam folder.</p>
        <Button variant="outline" onClick={resend} disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} Send the email again
        </Button>
        {note && <p role="status">{note}</p>}
      </div>
    </AuthCard>
  )
}

/** Where the link in the verification email lands. */
export function VerifyEmailPage() {
  const { key = '' } = useParams()
  const queryClient = useQueryClient()
  const [state, setState] = useState<'working' | 'signed-in' | 'confirmed' | 'invalid' | 'offline'>('working')
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return // StrictMode runs effects twice; a key works once
    started.current = true
    allauth
      .verifyEmail(key)
      .then(async (response) => {
        if (response.status === 200) {
          await queryClient.invalidateQueries({ queryKey: keys.session })
          setState('signed-in')
        } else if (response.status === 401) setState('confirmed')
        else setState('invalid')
      })
      .catch((err) => setState(isNetworkError(err) ? 'offline' : 'invalid'))
  }, [key, queryClient])

  if (state === 'signed-in') return <Navigate to="/" replace />
  return (
    <AuthCard title="Confirm your email">
      <div className="flex flex-col gap-4 text-sm text-text-secondary">
        {state === 'working' && (
          <p role="status" className="flex items-center gap-2">
            <Loader2 className="size-4 animate-spin" /> Confirming…
          </p>
        )}
        {state === 'confirmed' && (
          <>
            <p role="status" className="flex items-center gap-2 text-success-text">
              <CheckCircle2 className="size-5" aria-hidden="true" /> Your email is confirmed.
            </p>
            <Button asChild size="lg">
              <Link to="/login">Sign in</Link>
            </Button>
          </>
        )}
        {state === 'invalid' && (
          <>
            <p role="alert">This link has expired or was already used. Sign in, or create your account again.</p>
            <Link to="/login" className={linkClass}>
              Go to sign in
            </Link>
          </>
        )}
        {state === 'offline' && <p role="alert">{OFFLINE}</p>}
      </div>
    </AuthCard>
  )
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [result, setResult] = useState<AllauthResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await allauth.requestPasswordReset(email.trim())
      setResult(response)
      if (response.status === 200) setSent(true)
      else if (response.status === 429) setError('Please wait a minute before asking again.')
    } catch (err) {
      setError(isNetworkError(err) ? OFFLINE : 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  if (sent) {
    return (
      <AuthCard title="Check your email">
        <div className="flex flex-col gap-4 text-sm text-text-secondary">
          <MailCheck className="size-10 text-primary" aria-hidden="true" />
          <p>
            If <strong className="text-ink">{email}</strong> has a Syntropy account, we’ve sent it a link to choose a
            new password.
          </p>
          <Link to="/login" className={linkClass}>
            Back to sign in
          </Link>
        </div>
      </AuthCard>
    )
  }
  return (
    <AuthCard title="Forgot your password? We’ll email you a link to choose a new one.">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="email">Email</Label>
          <Input id="email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          <FieldErrors id="email-errors" messages={errorsFor(result, 'email')} />
        </div>
        <FormError messages={[error, ...errorsFor(result)]} />
        <Button type="submit" size="lg" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} Send the link
        </Button>
        <Link to="/login" className={`${linkClass} text-center text-sm`}>
          Back to sign in
        </Link>
      </form>
    </AuthCard>
  )
}

/** Where the link in the password-reset email lands. */
export function ResetPasswordPage() {
  const { key = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [password, setPassword] = useState('')
  const [result, setResult] = useState<AllauthResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await allauth.resetPassword(key, password)
      setResult(response)
      if (response.status === 200) {
        await queryClient.invalidateQueries({ queryKey: keys.session })
        navigate('/', { replace: true })
      } else if (response.status === 401) setDone(true)
    } catch (err) {
      setError(isNetworkError(err) ? OFFLINE : 'Something went wrong. Try again.')
    } finally {
      setBusy(false)
    }
  }

  if (done) {
    return (
      <AuthCard title="Password changed">
        <div className="flex flex-col gap-4 text-sm text-text-secondary">
          <p role="status" className="flex items-center gap-2 text-success-text">
            <CheckCircle2 className="size-5" aria-hidden="true" /> Your new password is set.
          </p>
          <Button asChild size="lg">
            <Link to="/login">Sign in</Link>
          </Button>
        </div>
      </AuthCard>
    )
  }
  const keyErrors = errorsFor(result, 'key')
  const passwordErrors = errorsFor(result, 'password')
  return (
    <AuthCard title="Choose a new password">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="password">New password</Label>
          <Input
            id="password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            aria-invalid={passwordErrors.length > 0 || undefined}
            aria-describedby="password-hint"
          />
          <p id="password-hint" className={passwordErrors.length ? 'text-sm text-danger' : 'text-xs text-text-muted'}>
            {passwordErrors.length ? passwordErrors.join(' ') : 'At least 8 characters. Avoid common words.'}
          </p>
        </div>
        <FormError
          messages={[error, ...(keyErrors.length ? ['This link has expired or was already used. Ask for a new one.'] : []), ...errorsFor(result)]}
        />
        <Button type="submit" size="lg" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} Save password
        </Button>
        {keyErrors.length > 0 && (
          <Link to="/account/reset-password" className={`${linkClass} text-center text-sm`}>
            Send me a new link
          </Link>
        )}
      </form>
    </AuthCard>
  )
}

/** Where Google sends people back (through the server). Signs in, or explains what went wrong. */
export function ProviderCallbackPage() {
  const [params] = useSearchParams()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const error = params.get('error')
  useEffect(() => {
    if (error) return
    void queryClient.invalidateQueries({ queryKey: keys.session }).then(() => navigate('/', { replace: true }))
  }, [error, queryClient, navigate])
  if (!error) return <AuthCard title="Signing you in…">{null}</AuthCard>
  return (
    <AuthCard title="We couldn't sign you in with Google">
      <p className="mb-4 text-text-secondary">
        {error === 'cancelled' ? 'The sign-in was cancelled.' : 'Google sign-in did not finish. Try again, or use your email and password.'}
      </p>
      <Link to="/login" className={linkClass}>
        Back to sign in
      </Link>
    </AuthCard>
  )
}
