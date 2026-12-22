import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'

import type { BusinessProfile, GenerationJob, Review, ReviewTable, SourceFile } from '@/api/setup'
import { AuthProvider } from '@/features/auth/AuthProvider'
import { LoginPage } from '@/features/auth/LoginPage'
import { useAuth } from '@/features/auth/auth-context'
import { WorkspaceContext } from '@/features/workspace/context'
import { workspace } from '@/test/render'

import { Building } from './Building'
import { ReviewPage } from './ReviewPage'
import { SetupWizard } from './SetupWizard'
import { StartPage } from './StartPage'
import { operationsFor, draftOf } from './structure-ops'

type Handler = (init?: RequestInit) => { status?: number; body?: unknown }

/** Answers fetch calls by "METHOD path"; records every call. */
function mockApi(routes: Record<string, Handler | object>) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const key = `${init?.method ?? 'GET'} ${String(input)}`
    const route = routes[key]
    if (!route) return new Response(JSON.stringify({ code: 'not_found', message: `No mock for ${key}` }), { status: 404 })
    const answer =
      typeof route === 'function' ? (route as Handler)(init) : 'status' in route && 'body' in route ? (route as { status: number; body: unknown }) : { body: route }
    const { status = 200, body = {} } = answer
    return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  })
}

function calls(fetch: ReturnType<typeof mockApi>, key: string) {
  return fetch.mock.calls.filter(([input, init]) => `${init?.method ?? 'GET'} ${String(input)}` === key)
}

function bodyOf(call: unknown[]) {
  return JSON.parse((call[1] as RequestInit).body as string)
}

function renderAt(path: string, element: ReactNode, { ws = workspace, inWorkspace = true } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const routed = (
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={path.split('?')[0]} element={element} />
        <Route path="*" element={<p>landed elsewhere</p>} />
        <Route path="/w/:slug/:page" element={<Landed />} />
      </Routes>
    </MemoryRouter>
  )
  return render(
    <QueryClientProvider client={client}>
      {inWorkspace ? (
        <WorkspaceContext.Provider value={{ workspace: ws, ssd: null, schemaVersion: 0, offline: false, tables: [] }}>{routed}</WorkspaceContext.Provider>
      ) : (
        <AuthProvider>{routed}</AuthProvider>
      )}
    </QueryClientProvider>,
  )
}

function Landed() {
  return <p>landed on {useLocation().pathname}</p>
}

const base = `/api/workspaces/${workspace.id}`
const setupWs = { ...workspace, status: 'setup' } as typeof workspace

const profile: BusinessProfile = {
  business_name: "Ade's Provisions",
  currency: 'NGN',
  business_type: 'retail_shop',
  size: 'just_me',
  description: 'We sell provisions and drinks. Some customers pay at month end.',
  quick_facts: ['I sell on credit'],
  no_files: false,
  step: 'records',
  consent_given: false,
}

const file: SourceFile = {
  id: 'f-1',
  name: 'sales.xlsx',
  kind: 'xlsx',
  size: 20480,
  status: 'ready',
  error: '',
  created_at: '2026-12-02T10:00:00Z',
  sheets: [
    {
      name: 'Sales',
      header_row: 3,
      row_count: 12,
      column_count: 3,
      columns: [
        { name: 'Date', filled: 12, distinct: 10, samples: [] },
        { name: 'Customer', filled: 12, distinct: 4, samples: [] },
        { name: 'Amount', filled: 12, distinct: 12, samples: [] },
      ],
      preview: [['13/01/2024', 'Ade', '₦1,200']],
      problems: [{ code: 'header_not_first_row', message: 'The headings start on row 3, not row 1.' }],
      included: true,
    },
    { name: 'Notes', header_row: 1, row_count: 0, column_count: 0, columns: [], preview: [], problems: [], included: false },
  ],
}

const stages = (states: string[], messages: string[] = []) =>
  ['Reading your files', 'Understanding your business', 'Checking the design', 'Matching your records', 'Ready for your review'].map(
    (label, i) => ({ key: `s${i}`, label, state: states[i] as 'done', message: messages[i] ?? '' }),
  )

const job = (over: Partial<GenerationJob> = {}): GenerationJob => ({
  id: 'job-1',
  status: 'running',
  stage: 'understanding',
  stages: stages(['done', 'running', 'waiting', 'waiting', 'waiting'], ['Read 12 rows from 1 file']),
  must_decide: 0,
  activation_report: null,
  created_at: '2026-12-02T10:00:00Z',
  ...over,
})

beforeEach(() => {
  document.cookie = 'csrftoken=test-token'
})
afterEach(() => vi.restoreAllMocks())

describe('starting a business', () => {
  it('creates the workspace and moves on to describing it', async () => {
    const fetch = mockApi({
      'POST /api/onboarding/': { status: 201, body: { workspace: { ...setupWs, slug: 'ades' }, profile } },
    })
    renderAt('/start', <StartPage />, { inWorkspace: false })
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Give your business a name.')
    await userEvent.type(screen.getByLabelText('Business name'), "Ade's Provisions")
    await userEvent.click(screen.getByRole('button', { name: 'Pharmacy' }))
    await userEvent.click(screen.getByRole('button', { name: '2 to 5' }))
    await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByText('landed on /w/ades/setup')).toBeInTheDocument()
    expect(bodyOf(calls(fetch, 'POST /api/onboarding/')[0])).toEqual({
      business_name: "Ade's Provisions",
      business_type: 'pharmacy',
      size: '2_5',
      currency: 'NGN',
    })
  })
})

describe('leaving the first setup page', () => {
  /** Like the app's RequireAuth: signed-out people go to the sign-in page. */
  function Guarded() {
    const { user, loading } = useAuth()
    if (loading) return null
    return user ? <StartPage /> : <LoginPage />
  }

  it('signs out and shows the sign-in page', async () => {
    const fetch = mockApi({
      'GET /api/auth/session/': { authenticated: true, user: { id: 7, username: 'ade', first_name: '', email: 'ade@example.com' } },
      'POST /api/auth/logout/': { status: 204, body: null },
    })
    renderAt('/start', <Guarded />, { inWorkspace: false })
    expect(await screen.findByText('ade@example.com')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByLabelText('Email or username')).toBeInTheDocument()
    expect(calls(fetch, 'POST /api/auth/logout/')).toHaveLength(1)
  })
})

describe('the setup wizard', () => {
  it('resumes at the saved step and shows each file with its sheets and problems', async () => {
    let excluded = ['Notes']
    const fetch = mockApi({
      [`GET ${base}/onboarding/`]: profile,
      [`GET ${base}/generation-jobs/`]: { status: 404, body: { code: 'not_found' } },
      [`GET ${base}/source-files/`]: () => ({ body: [{ ...file, sheets: file.sheets.map((s) => ({ ...s, included: !excluded.includes(s.name) })) }] }),
      [`PATCH ${base}/source-files/f-1/`]: (init) => {
        excluded = JSON.parse(init!.body as string).excluded_sheets
        return { body: file }
      },
    })
    renderAt('/w/ades/setup', <SetupWizard />, { ws: setupWs })
    expect(await screen.findByText('Add your records')).toBeInTheDocument()
    expect(screen.getByText(/Step 3 of 4/)).toBeInTheDocument()
    expect(await screen.findByText('sales.xlsx')).toBeInTheDocument()
    expect(screen.getByText('12 rows, 3 columns')).toBeInTheDocument()
    expect(screen.getByText('The headings start on row 3, not row 1.')).toBeInTheDocument()
    expect(screen.getByText('Left out')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Notes' }))
    await waitFor(() => expect(calls(fetch, `PATCH ${base}/source-files/f-1/`)).toHaveLength(1))
    expect(excluded).toEqual([])
  })

  it('uploads files as multipart with the CSRF token', async () => {
    let files: SourceFile[] = []
    const fetch = mockApi({
      [`GET ${base}/onboarding/`]: profile,
      [`GET ${base}/generation-jobs/`]: { status: 404, body: {} },
      [`GET ${base}/source-files/`]: () => ({ body: files }),
      [`POST ${base}/source-files/`]: () => {
        files = [file]
        return { status: 201, body: file }
      },
    })
    renderAt('/w/ades/setup', <SetupWizard />, { ws: setupWs })
    await screen.findByText('Add your records')
    await userEvent.upload(screen.getByTestId('file-input'), new File(['Date,Amount\n'], 'sales.csv', { type: 'text/csv' }))
    expect(await screen.findByText('sales.xlsx')).toBeInTheDocument()
    const [, init] = calls(fetch, `POST ${base}/source-files/`)[0]
    expect(init!.body).toBeInstanceOf(FormData)
    expect((init!.headers as Record<string, string>)['X-CSRFToken']).toBe('test-token')
  })

  it('lets someone with no files build from the description', async () => {
    const fetch = mockApi({
      [`GET ${base}/onboarding/`]: profile,
      [`GET ${base}/generation-jobs/`]: { status: 404, body: {} },
      [`GET ${base}/source-files/`]: [],
      [`PATCH ${base}/onboarding/`]: (init) => ({ body: { ...profile, ...JSON.parse(init!.body as string) } }),
    })
    renderAt('/w/ades/setup', <SetupWizard />, { ws: setupWs })
    await userEvent.click(await screen.findByRole('button', { name: "I don't have files yet" }))
    expect(await screen.findByText('Ready to build your workspace')).toBeInTheDocument()
    expect(bodyOf(calls(fetch, `PATCH ${base}/onboarding/`)[0])).toEqual({ no_files: true, step: 'review' })
  })

  it('needs consent, then starts the build and opens the generation screen', async () => {
    const fetch = mockApi({
      [`GET ${base}/onboarding/`]: { ...profile, step: 'review' },
      [`GET ${base}/generation-jobs/`]: { status: 404, body: {} },
      [`GET ${base}/source-files/`]: [file],
      [`PATCH ${base}/onboarding/`]: { ...profile, consent_given: true },
      [`POST ${base}/generation-jobs/`]: { status: 202, body: job({ status: 'queued' }) },
    })
    renderAt('/w/ades/setup', <SetupWizard />, { ws: setupWs })
    expect(await screen.findByText(/Nigeria Data Protection Act 2023/)).toBeInTheDocument()
    expect(await screen.findByText('sales.xlsx')).toBeInTheDocument()
    const build = screen.getByRole('button', { name: 'Build my workspace' })
    expect(build).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: 'I agree to this' }))
    await userEvent.click(build)
    expect(await screen.findByText('landed on /w/ades-provisions/building')).toBeInTheDocument()
    expect(bodyOf(calls(fetch, `PATCH ${base}/onboarding/`)[0])).toEqual({ consent: true })
    expect(calls(fetch, `POST ${base}/generation-jobs/`)).toHaveLength(1)
  })

  it('only lets the owner or an admin set up', () => {
    renderAt('/w/ades/setup', <SetupWizard />, { ws: { ...setupWs, role: 'editor' } as typeof workspace })
    expect(screen.getByText('Only the owner can set this up')).toBeInTheDocument()
  })
})

describe('the generation screen', () => {
  it('shows each stage with its live message', async () => {
    mockApi({ [`GET ${base}/generation-jobs/`]: job() })
    renderAt('/w/ades/building', <Building />, { ws: setupWs })
    expect(await screen.findByText('Building your workspace')).toBeInTheDocument()
    expect(screen.getByText(/You can leave this page/)).toBeInTheDocument()
    expect(screen.getByText('Read 12 rows from 1 file')).toBeInTheDocument()
    expect(screen.getByText('(in progress)')).toBeInTheDocument()
  })

  it('asks for more information instead of a dead end', async () => {
    mockApi({
      [`GET ${base}/generation-jobs/`]: job({
        status: 'needs_info',
        error_message: 'We need a bit more information about what you sell.',
        stages: stages(['done', 'failed', 'waiting', 'waiting', 'waiting']),
      }),
    })
    renderAt('/w/ades/building', <Building />, { ws: setupWs })
    expect(await screen.findByText('We need a bit more information')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Add more detail' })).toHaveAttribute('href', '/w/ades-provisions/setup')
  })

  it('tries again after a failure', async () => {
    const fetch = mockApi({
      [`GET ${base}/generation-jobs/`]: job({
        status: 'failed',
        error_message: "We couldn't reach our AI service just now. Please try again.",
        stages: stages(['done', 'failed', 'waiting', 'waiting', 'waiting']),
      }),
      [`POST ${base}/generation-jobs/job-1/retry/`]: { status: 202, body: job({ status: 'queued' }) },
    })
    renderAt('/w/ades/building', <Building />, { ws: setupWs })
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Building your workspace')).toBeInTheDocument()
    expect(calls(fetch, `POST ${base}/generation-jobs/job-1/retry/`)).toHaveLength(1)
  })
})

const table: ReviewTable = {
  id: 't_sales',
  key: 'sales',
  label: 'Sales',
  description: null,
  icon: 'receipt',
  records: 12,
  sentence: '12 sales.',
  fields: [
    {
      id: 'f_amount',
      key: 'amount',
      label: 'Amount',
      type: 'money',
      logical_type: 'decimal',
      required: true,
      unique: false,
      display_role: null,
      options: [],
      source_column: 'Amount',
    },
    {
      id: 'f_status',
      key: 'status',
      label: 'Status',
      type: 'enum',
      logical_type: 'enum',
      required: false,
      unique: false,
      display_role: null,
      options: ['Paid', 'Owing'],
      source_column: 'Status',
    },
  ],
}

const valueItem = {
  id: 'i-1',
  kind: 'unreadable_value',
  severity: 'must_decide' as const,
  group_key: 'f_amount',
  message: "We couldn't read 'paid half' in 'Amount' (row 5) as an amount of money.",
  source_file: 'sales.xlsx',
  source_sheet: 'Sales',
  source_row: 5,
  choices: ['value', 'skip_row'],
  payload: { value: 'paid half', column: 'Amount' },
  status: 'open' as const,
  resolution: null,
}

const review = (over: Partial<Review> = {}): Review => ({
  job: job({ status: 'ready', stages: stages(['done', 'done', 'done', 'done', 'done']), must_decide: 3 }),
  summary: 'A provisions shop that sells to customers on credit.',
  tables: [table],
  relationships: [],
  reconciliation: [
    { kind: 'count', table_id: 't_sales', label: 'Sales', file: 'sales.xlsx', sheet: 'Sales', matches: true, source: 12, imported: 12 },
    {
      kind: 'total',
      table_id: 't_sales',
      label: 'Amount',
      file: 'sales.xlsx',
      sheet: 'Sales',
      matches: false,
      source: '18400.00',
      imported: '17200.00',
      difference: '-1200.00',
      currency: 'NGN',
    },
  ],
  groups: [
    {
      kind: 'unreadable_value',
      group_key: 'f_amount',
      title: "Values we couldn't read: Amount",
      severity: 'must_decide',
      open: 2,
      total: 2,
      choices: ['skip_row'],
      items: [valueItem, { ...valueItem, id: 'i-2', source_row: 9, message: "We couldn't read '1,20,0' in 'Amount' (row 9)." }],
    },
  ],
  assumptions: [
    {
      id: 'a-1',
      kind: 'totals_row',
      severity: 'assumed',
      group_key: '',
      message: 'Row 14 of Sales looks like a totals row, so we left it out.',
      source_file: 'sales.xlsx',
      source_sheet: 'Sales',
      source_row: 14,
      choices: ['undo'],
      payload: {},
      undoable: true,
      status: 'open',
      resolution: null,
    },
  ],
  must_decide: 3,
  can_activate: false,
  cost_usd: '0.012300',
  ...over,
})

function reviewApi() {
  return mockApi({
    [`GET ${base}/generation-jobs/`]: review().job,
    [`GET ${base}/review/`]: review(),
    [`POST ${base}/review-items/resolve/`]: review(),
    [`POST ${base}/review/structure/`]: review(),
  })
}

describe('the review screen', () => {
  it('summarises the business and shows a mismatch with its exact difference', async () => {
    reviewApi()
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    expect(await screen.findByText("Here's your workspace")).toBeInTheDocument()
    expect(screen.getByText('A provisions shop that sells to customers on credit.')).toBeInTheDocument()
    expect(screen.getByText('12 rows in sales.xlsx → 12 records in Sales')).toBeInTheDocument()
    expect(screen.getByText(/Amount total ₦17,200\.00, but your file adds up to ₦18,400\.00\. Difference: -₦1,200\.00/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Activate workspace' })).toBeDisabled()
    expect(screen.getByText(/3 things still need your decision/)).toBeInTheDocument()
  })

  it('sends a batch decision for a group and a typed value for one row', async () => {
    const fetch = reviewApi()
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    const group = (await screen.findByText("Values we couldn't read: Amount")).closest('div.rounded-lg') as HTMLElement
    await userEvent.click(within(group).getAllByRole('button', { name: 'Skip this row' })[0])
    await waitFor(() => expect(calls(fetch, `POST ${base}/review-items/resolve/`)).toHaveLength(1))
    expect(bodyOf(calls(fetch, `POST ${base}/review-items/resolve/`)[0])).toEqual({
      decisions: [{ group: { kind: 'unreadable_value', group_key: 'f_amount' }, choice: 'skip_row' }],
    })
    expect(within(group).getByText('sales.xlsx, sheet Sales, row 5')).toBeInTheDocument()

    await userEvent.click(within(group).getAllByRole('button', { name: 'Type the right value' })[0])
    await userEvent.type(screen.getByLabelText('The right value'), '600')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls(fetch, `POST ${base}/review-items/resolve/`)).toHaveLength(2))
    expect(bodyOf(calls(fetch, `POST ${base}/review-items/resolve/`)[1])).toEqual({
      decisions: [{ item: 'i-1', choice: 'value', value: '600' }],
    })
  })

  it('undoes an assumption', async () => {
    const fetch = reviewApi()
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(calls(fetch, `POST ${base}/review-items/resolve/`)).toHaveLength(1))
    expect(bodyOf(calls(fetch, `POST ${base}/review-items/resolve/`)[0])).toEqual({ decisions: [{ item: 'a-1', choice: 'undo' }] })
  })

  it('shows where a worked-out value came from and lets the owner type it in instead', async () => {
    const worked = {
      ...review().assumptions[0],
      id: 'a-2',
      kind: 'worked_out',
      message: 'Amount in Sales is worked out: Quantity × Unit price of the product.',
      source_file: null,
      source_sheet: null,
      source_row: null,
      payload: { origin: 'data' },
    }
    const fetch = mockApi({
      [`GET ${base}/generation-jobs/`]: review().job,
      [`GET ${base}/review/`]: review({ assumptions: [worked] }),
      [`POST ${base}/review-items/resolve/`]: review(),
    })
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    expect(await screen.findByText('Checked against your rows')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Type it in instead' }))
    await waitFor(() => expect(calls(fetch, `POST ${base}/review-items/resolve/`)).toHaveLength(1))
    expect(bodyOf(calls(fetch, `POST ${base}/review-items/resolve/`)[0])).toEqual({ decisions: [{ item: 'a-2', choice: 'undo' }] })
  })

  it('renames a table and changes a field type in one save', async () => {
    const fetch = reviewApi()
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Sales' }))
    const name = screen.getByLabelText('Table name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Orders')
    await userEvent.selectOptions(screen.getByLabelText('Type of Amount'), 'decimal')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(calls(fetch, `POST ${base}/review/structure/`)).toHaveLength(1))
    expect(bodyOf(calls(fetch, `POST ${base}/review/structure/`)[0])).toEqual({
      operations: [
        { op: 'rename_table', table_id: 't_sales', label: 'Orders' },
        { op: 'change_type', field_id: 'f_amount', type: 'decimal' },
      ],
    })
  })
})

describe('activation', () => {
  const readyJob = job({ status: 'ready', stages: stages(['done', 'done', 'done', 'done', 'done']) })

  it('activates, waits for the import and lands on Home', async () => {
    let activated = false
    const fetch = mockApi({
      [`GET ${base}/generation-jobs/`]: () => ({
        body: activated ? { ...readyJob, activation_status: 'done', activation_report: { tables: { t_sales: 12 }, flagged: 0 } } : readyJob,
      }),
      [`GET ${base}/review/`]: review({ must_decide: 0, can_activate: true }),
      [`POST ${base}/activate/`]: () => {
        activated = true
        return { status: 202, body: { ...readyJob, activation_status: 'queued' } }
      },
    })
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    expect(await screen.findByText(/Everything is checked/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Activate workspace' }))
    expect(await screen.findByText(/Bringing in your records/)).toBeInTheDocument()
    expect(await screen.findByText('landed on /w/ades-provisions/home', {}, { timeout: 4000 })).toBeInTheDocument()
    expect(calls(fetch, `POST ${base}/activate/`)).toHaveLength(1)
  })

  it('explains a failed import and lets the owner try again', async () => {
    mockApi({
      [`GET ${base}/generation-jobs/`]: {
        ...readyJob,
        activation_status: 'failed',
        activation_error: '1 record(s) in Sales couldn\'t be saved, so nothing was imported.',
      },
      [`GET ${base}/review/`]: review({ must_decide: 0, can_activate: true }),
    })
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    expect(await screen.findByRole('alert')).toHaveTextContent("couldn't be saved, so nothing was imported")
    expect(screen.getByRole('button', { name: 'Activate workspace' })).toBeEnabled()
  })

  it('reloads the review after a failed activation, which may have found new questions', async () => {
    const fetch = mockApi({
      [`GET ${base}/generation-jobs/`]: { ...readyJob, activation_status: 'failed', activation_error: '1 new question came up in your review.' },
      [`GET ${base}/review/`]: review({ must_decide: 0, can_activate: true }),
    })
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    await screen.findByRole('alert')
    await waitFor(() => expect(calls(fetch, `GET ${base}/review/`).length).toBeGreaterThanOrEqual(2))
  })

  it('offers to start again with a fresh design', async () => {
    mockApi({
      [`GET ${base}/generation-jobs/`]: readyJob,
      [`GET ${base}/review/`]: review({ must_decide: 0, can_activate: true }),
    })
    renderAt('/w/ades/review', <ReviewPage />, { ws: setupWs })
    expect(await screen.findByRole('link', { name: 'Start again' })).toHaveAttribute('href', '/w/ades-provisions/setup?again=1')
  })
})

describe('starting again', () => {
  it('opens the first step even though a build is ready', async () => {
    mockApi({
      [`GET ${base}/onboarding/`]: profile,
      [`GET ${base}/generation-jobs/`]: job({ status: 'ready', stages: stages(['done', 'done', 'done', 'done', 'done']) }),
      [`GET ${base}/source-files/`]: [],
    })
    renderAt('/w/ades/setup?again=1', <SetupWizard />, { ws: setupWs })
    expect(await screen.findByText(/Step 2 of 4|Step 1 of 4|Tell us about/)).toBeInTheDocument()
    expect(screen.queryByText(/landed/)).not.toBeInTheDocument()
  })
})

describe('structure edits', () => {
  it('only sends what changed, and options only for choice lists', () => {
    const draft = draftOf(table)
    expect(operationsFor(table, draft)).toEqual([])
    draft.fields.f_status = { ...draft.fields.f_status, options: 'Paid, Owing, Part paid', required: true }
    draft.fields.f_amount = { ...draft.fields.f_amount, label: '  ', options: 'ignored' }
    expect(operationsFor(table, draft)).toEqual([
      { op: 'set_required', field_id: 'f_status', required: true },
      { op: 'set_options', field_id: 'f_status', options: ['Paid', 'Owing', 'Part paid'] },
    ])
  })
})
