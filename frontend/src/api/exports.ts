import { ApiError, NetworkError } from './client'

export const exportPaths = {
  table: (ws: string, table: string) => `/api/workspaces/${ws}/tables/${table}/export/`,
  report: (ws: string, report: string, kind: 'csv' | 'pdf') => `/api/workspaces/${ws}/reports/${report}/export/${kind}/`,
}

/** The file name the server chose (Content-Disposition), or the fallback. */
export function fileName(disposition: string | null, fallback: string): string {
  const match = disposition?.match(/filename="([^"]+)"/)
  return match?.[1] ?? fallback
}

/**
 * Fetch an export and save it on the device. A plain link can't show the server's reason when
 * an export is refused (too many rows, no connection), so the file comes through fetch.
 */
export async function downloadExport(path: string, params: URLSearchParams | undefined, fallback: string): Promise<void> {
  const query = params?.toString()
  const url = query ? `${path}?${query}` : path
  let response: Response
  try {
    response = await fetch(url, { credentials: 'same-origin' })
  } catch (error) {
    throw new NetworkError(error)
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as Record<string, unknown>
    throw new ApiError(response.status, body)
  }
  const blob = await response.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = fileName(response.headers.get('content-disposition'), fallback)
  document.body.appendChild(link)
  link.click()
  link.remove()
  // Give the browser a moment to start the download before the URL goes away.
  window.setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
}
