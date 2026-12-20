import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'

import { keys } from '@/api/hooks'
import { AuthContext } from '@/features/auth/auth-context'
import { workspace } from '@/test/render'

import { WorkspaceSwitcher } from './AppShell'

describe('the business switcher', () => {
  it('lists your businesses and leads to a new one', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(keys.workspaces, [workspace, { ...workspace, id: 'ws-2', name: 'Bola PSD', slug: 'bola-psd', status: 'setup' }])
    const auth = { user: { id: 1 } } as unknown as React.ContextType<typeof AuthContext>
    render(
      <QueryClientProvider client={client}>
        <AuthContext.Provider value={auth}>
          <MemoryRouter>
            <WorkspaceSwitcher current={workspace.slug} name={workspace.name} />
          </MemoryRouter>
        </AuthContext.Provider>
      </QueryClientProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: /Ade's Provisions/ }))
    const menu = screen.getByRole('menu', { name: 'Your businesses' })
    expect(menu).toHaveTextContent('Bola PSD')
    expect(menu).toHaveTextContent('Setting up')
    expect(screen.getByRole('menuitem', { name: /Bola PSD/ })).toHaveAttribute('href', '/w/bola-psd/home')
    expect(screen.getByRole('menuitem', { name: /New business/ })).toHaveAttribute('href', '/start')
  })
})
