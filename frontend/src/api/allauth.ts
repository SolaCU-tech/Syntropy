/**
 * The django-allauth headless API (browser client) for sign-up, email verification and
 * password reset. Same origin, same session cookie and CSRF token as the rest of the API
 * (ADR-24). Its responses have their own shape: `{ status, data?, errors? }`.
 */
import { api, NetworkError, paths } from './client'

const BASE = '/api/allauth/browser/v1'

export type AllauthError = { message: string; code: string; param?: string }
export type AllauthResponse = {
  status: number
  data?: { flows?: { id: string; is_pending?: boolean }[] } & Record<string, unknown>
  errors?: AllauthError[]
}

function csrfToken(): string | undefined {
  return document.cookie
    .split('; ')
    .find((c) => c.startsWith('csrftoken='))
    ?.split('=')[1]
}

async function post(path: string, body: Record<string, string>): Promise<AllauthResponse> {
  if (!csrfToken()) await api(paths.session) // sets the CSRF cookie
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrfToken() ?? '' },
      body: JSON.stringify(body),
      credentials: 'same-origin',
    })
  } catch (error) {
    throw new NetworkError(error)
  }
  const data = (await response.json().catch(() => ({ status: response.status }))) as AllauthResponse
  return { ...data, status: response.status }
}

export const allauth = {
  signup: (email: string, password: string, firstName: string) =>
    post('/auth/signup', { email, password, first_name: firstName }),
  verifyEmail: (key: string) => post('/auth/email/verify', { key }),
  resendVerification: () => post('/auth/email/verify/resend', {}),
  requestPasswordReset: (email: string) => post('/auth/password/request', { email }),
  resetPassword: (key: string, password: string) => post('/auth/password/reset', { key, password }),
}

/** Errors for one field (by allauth's `param`), or the ones not tied to a field. */
export function errorsFor(response: AllauthResponse | null, param?: string): string[] {
  return (response?.errors ?? []).filter((e) => (param ? e.param === param : !e.param)).map((e) => e.message)
}

export function isPending(response: AllauthResponse, flow: string): boolean {
  return response.status === 401 && !!response.data?.flows?.some((f) => f.id === flow && f.is_pending)
}
