import { Loader2 } from 'lucide-react'
import { useEffect } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { ApiError, isNetworkError } from '@/api/client'
import { ROLE_HELP, ROLE_LABELS, useAcceptInvitation, useInvitationPreview } from '@/api/team'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/features/auth/auth-context'
import { AuthCard } from '@/features/auth/AuthCard'

/** Remembered across sign-up and email verification, so the invitation is picked up after. */
export const PENDING_INVITE = 'syntropy-invite'

const linkClass = 'font-medium text-primary underline-offset-4 hover:underline'

/** Joining a workspace from an emailed invitation (spec section 15). */
export function InvitePage() {
  const { token = '' } = useParams()
  const { user, loading, logout } = useAuth()
  const preview = useInvitationPreview(token)
  const accept = useAcceptInvitation()
  const navigate = useNavigate()

  useEffect(() => {
    localStorage.setItem(PENDING_INVITE, token)
  }, [token])

  if (preview.isPending || loading) {
    return <AuthCard title="Opening your invitation…">{null}</AuthCard>
  }
  if (preview.error || !preview.data) {
    localStorage.removeItem(PENDING_INVITE)
    return (
      <AuthCard title="This invitation can't be used">
        <p className="mb-4 text-text-secondary">
          {isNetworkError(preview.error) ? 'You are offline. Opening an invitation needs a connection.' : "It may have been cancelled or already used. Ask the person who invited you for a new one."}
        </p>
        <Link to="/" className={linkClass}>
          Go to Syntropy
        </Link>
      </AuthCard>
    )
  }

  const invitation = preview.data
  const title = `${invitation.invited_by ?? 'Someone'} invited you to ${invitation.workspace_name}`
  if (invitation.expired) {
    return (
      <AuthCard title={title}>
        <p className="text-text-secondary">This invitation has expired. Ask {invitation.invited_by ?? 'them'} to send a new one.</p>
      </AuthCard>
    )
  }

  const role = (
    <p className="mb-6 text-text-secondary">
      You'll join as <strong className="text-ink">{ROLE_LABELS[invitation.role]}</strong>. {ROLE_HELP[invitation.role]}
    </p>
  )

  if (!user) {
    return (
      <AuthCard title={title}>
        {role}
        <p className="mb-4 text-sm text-text-secondary">
          Sign in or create an account with <strong>{invitation.email}</strong> to accept.
        </p>
        <div className="flex flex-col gap-2">
          <Button size="lg" onClick={() => navigate('/login')}>
            Sign in
          </Button>
          <Button size="lg" variant="outline" onClick={() => navigate('/signup')}>
            Create an account
          </Button>
        </div>
      </AuthCard>
    )
  }

  const wrongUser = (user.email ?? '').toLowerCase() !== invitation.email.toLowerCase()
  const failure =
    accept.error instanceof ApiError ? accept.error.message : accept.error ? 'Something went wrong. Try again.' : null
  return (
    <AuthCard title={title}>
      {role}
      {wrongUser ? (
        <>
          <p className="mb-4 text-sm text-text-secondary">
            This invitation is for <strong>{invitation.email}</strong>, but you're signed in as {user.email || user.username}.
          </p>
          <Button size="lg" variant="outline" className="w-full" onClick={() => void logout()}>
            Sign out and switch account
          </Button>
        </>
      ) : (
        <>
          {failure && (
            <p role="alert" className="mb-3 text-sm text-danger">
              {failure}
            </p>
          )}
          <Button
            size="lg"
            className="w-full"
            disabled={accept.isPending}
            onClick={() =>
              accept.mutate(token, {
                onSuccess: (workspace) => {
                  localStorage.removeItem(PENDING_INVITE)
                  navigate(`/w/${workspace.slug}/home`, { replace: true })
                },
              })
            }
          >
            {accept.isPending && <Loader2 className="animate-spin" />} Join {invitation.workspace_name}
          </Button>
        </>
      )}
    </AuthCard>
  )
}
