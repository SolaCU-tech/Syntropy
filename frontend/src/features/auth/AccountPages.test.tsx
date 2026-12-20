import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import { AuthContext } from './auth-context'
import { ForgotPasswordPage, SignupPage, VerifyEmailPage } from './AccountPages'

function renderAt(path: string, routes: { path: string; element: React.ReactNode }[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AuthContext.Provider value={{ user: null, loading: false, login: vi.fn(), logout: vi.fn() }}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            {routes.map((r) => (
              <Route key={r.path} path={r.path} element={r.element} />
            ))}
            <Route path="/" element={<p>home</p>} />
            <Route path="/login" element={<p>login page</p>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  )
}

function respond(status: number, body: object) {
  return Promise.resolve(new Response(JSON.stringify({ status, ...body }), { status, headers: { 'Content-Type': 'application/json' } }))
}

beforeEach(() => {
  document.cookie = 'csrftoken=test-token'
})
afterEach(() => vi.restoreAllMocks())

describe('sign-up', () => {
  it('asks the person to check their email after signing up', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => respond(401, { data: { flows: [{ id: 'verify_email', is_pending: true }] } }))
    renderAt('/signup', [{ path: '/signup', element: <SignupPage /> }])
    await userEvent.type(screen.getByLabelText('Your name'), 'Bisi')
    await userEvent.type(screen.getByLabelText('Email'), 'bisi@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'a-long-passphrase')
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('Check your email')).toBeInTheDocument()
    expect(screen.getByText('bisi@example.com')).toBeInTheDocument()
    const [url, init] = fetch.mock.calls.find(([u]) => String(u).endsWith('/auth/signup'))!
    expect(url).toBe('/api/allauth/browser/v1/auth/signup')
    expect(JSON.parse(init!.body as string)).toEqual({ email: 'bisi@example.com', password: 'a-long-passphrase', first_name: 'Bisi' })
    expect((init!.headers as Record<string, string>)['X-CSRFToken']).toBe('test-token')
  })

  it('shows field errors from the server next to the field', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() =>
      respond(400, { errors: [{ message: 'A user is already registered with this email address.', code: 'email_taken', param: 'email' }] }),
    )
    renderAt('/signup', [{ path: '/signup', element: <SignupPage /> }])
    await userEvent.type(screen.getByLabelText('Your name'), 'Bisi')
    await userEvent.type(screen.getByLabelText('Email'), 'bisi@example.com')
    await userEvent.type(screen.getByLabelText('Password'), 'a-long-passphrase')
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText('A user is already registered with this email address.')).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveAttribute('aria-invalid', 'true')
  })
})

describe('the verification link', () => {
  it('confirms the email and offers sign-in', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => respond(401, { data: { flows: [] } }))
    renderAt('/account/verify-email/abc%3A123', [{ path: '/account/verify-email/:key', element: <VerifyEmailPage /> }])
    expect(await screen.findByText('Your email is confirmed.')).toBeInTheDocument()
    expect(JSON.parse(fetch.mock.calls[0][1]!.body as string)).toEqual({ key: 'abc:123' })
  })

  it('explains an expired link', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => respond(400, { errors: [{ message: 'Invalid', code: 'invalid_or_expired_key', param: 'key' }] }))
    renderAt('/account/verify-email/old', [{ path: '/account/verify-email/:key', element: <VerifyEmailPage /> }])
    expect(await screen.findByText(/expired or was already used/)).toBeInTheDocument()
  })
})

it('password reset never reveals whether an account exists', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(() => respond(200, {}))
  renderAt('/account/reset-password', [{ path: '/account/reset-password', element: <ForgotPasswordPage /> }])
  await userEvent.type(screen.getByLabelText('Email'), 'who@example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Send the link' }))
  expect(await screen.findByText(/If/)).toHaveTextContent('If who@example.com has a Syntropy account')
})
