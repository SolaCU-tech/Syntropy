import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'

import { GoogleButton } from './GoogleButton'

function respond(providers: { id: string; name: string }[]) {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
    new Response(JSON.stringify({ status: 200, data: { socialaccount: { providers } } }), { status: 200 }),
  )
}

function renderButton() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <GoogleButton />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('Continue with Google', () => {
  it('appears when the server has a Google client', async () => {
    respond([{ id: 'google', name: 'Google' }])
    renderButton()
    expect(await screen.findByRole('button', { name: /Continue with Google/ })).toBeInTheDocument()
  })

  it('stays hidden otherwise', async () => {
    respond([])
    const { container } = renderButton()
    await new Promise((r) => setTimeout(r, 20))
    expect(container).toBeEmptyDOMElement()
  })
})
