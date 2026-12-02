/**
 * Error tracking in the browser (Phase 3.5). Sentry loads only when VITE_SENTRY_DSN is set, as
 * a separate chunk, so the first load on low-end phones stays light. Reports carry the
 * workspace ID as a tag and never record values: no request bodies, query strings, user
 * details, typed input or console output.
 */
import type { Breadcrumb, ErrorEvent } from '@sentry/react'

type SentryModule = typeof import('@sentry/react')

let sentry: SentryModule | null = null
let pendingWorkspace: string | null = null

function stripQuery(url: string | undefined): string | undefined {
  return url?.split('?')[0]?.split('#')[0]
}

export function scrubEvent(event: ErrorEvent): ErrorEvent {
  delete event.user
  if (event.request) {
    delete event.request.data
    delete event.request.cookies
    delete event.request.query_string
    event.request.url = stripQuery(event.request.url)
    if (event.request.headers) {
      const ua = event.request.headers['User-Agent']
      event.request.headers = ua ? { 'User-Agent': ua } : {}
    }
  }
  return event
}

export function scrubBreadcrumb(crumb: Breadcrumb): Breadcrumb | null {
  // Console output and typed input can hold business data.
  if (crumb.category === 'console' || crumb.category === 'ui.input') return null
  if (crumb.category === 'fetch' || crumb.category === 'xhr' || crumb.category === 'navigation') {
    const data = { ...crumb.data }
    for (const key of ['url', 'from', 'to']) {
      if (typeof data[key] === 'string') data[key] = stripQuery(data[key] as string)
    }
    delete data.request_body_size
    delete data.response_body_size
    return { ...crumb, data }
  }
  return crumb
}

export async function initMonitoring(): Promise<boolean> {
  const dsn = import.meta.env.VITE_SENTRY_DSN as string | undefined
  if (!dsn) return false
  const Sentry = await import('@sentry/react')
  Sentry.init({
    dsn,
    environment: import.meta.env.MODE,
    release: import.meta.env.VITE_SENTRY_RELEASE as string | undefined,
    dataCollection: {
      userInfo: false,
      cookies: false,
      httpHeaders: false,
      httpBodies: [],
      urlQueryParams: false,
      stackFrameVariables: false,
    },
    beforeSend: scrubEvent,
    beforeBreadcrumb: scrubBreadcrumb,
  })
  sentry = Sentry
  if (pendingWorkspace) Sentry.setTag('workspace_id', pendingWorkspace)
  return true
}

/** Tag later error reports with the workspace on screen (null when none). */
export function tagWorkspace(workspaceId: string | null) {
  pendingWorkspace = workspaceId
  sentry?.setTag('workspace_id', workspaceId ?? '-')
}
