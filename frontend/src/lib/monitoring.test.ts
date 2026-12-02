import type { ErrorEvent } from '@sentry/react'

import { scrubBreadcrumb, scrubEvent } from './monitoring'

describe('error reports', () => {
  it('drop request bodies, query strings, cookies and the user', () => {
    const event = scrubEvent({
      type: undefined,
      user: { email: 'a@b.c' },
      request: {
        url: 'https://app.test/w/shop/tables/sales?q=Mama%20Bisi',
        data: { name: 'Mama Bisi' },
        cookies: { sessionid: 's' },
        query_string: 'q=Mama',
        headers: { 'User-Agent': 'UA', Cookie: 'sessionid=s' },
      },
      tags: { workspace_id: 'ws-1' },
    } as ErrorEvent)
    const text = JSON.stringify(event)
    expect(text).not.toContain('Mama')
    expect(text).not.toContain('sessionid')
    expect(event.request?.url).toBe('https://app.test/w/shop/tables/sales')
    expect(event.request?.headers).toEqual({ 'User-Agent': 'UA' })
    expect(event.tags).toEqual({ workspace_id: 'ws-1' })
  })

  it('drop console and typed-input breadcrumbs and strip query strings from requests', () => {
    expect(scrubBreadcrumb({ category: 'console', message: 'Mama Bisi' })).toBeNull()
    expect(scrubBreadcrumb({ category: 'ui.input', message: 'input#name' })).toBeNull()
    const crumb = scrubBreadcrumb({ category: 'fetch', data: { url: '/api/x/?search=Mama', method: 'GET' } })
    expect(crumb?.data).toEqual({ url: '/api/x/', method: 'GET' })
    expect(scrubBreadcrumb({ category: 'ui.click', message: 'button' })).toEqual({ category: 'ui.click', message: 'button' })
  })
})
