import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense, type ReactNode } from 'react'
import { createBrowserRouter, Navigate, Outlet, RouterProvider, type RouteObject } from 'react-router'

import { isNetworkError } from '@/api/client'
import { useWorkspaces } from '@/api/hooks'
import { EmptyState } from '@/components/ui/field'
import { ToastProvider } from '@/components/toast'
import { useAuth } from '@/features/auth/auth-context'
import { AuthProvider } from '@/features/auth/AuthProvider'
import { LoginPage } from '@/features/auth/LoginPage'
import { Home } from '@/features/home/Home'
import { SetupCard } from '@/features/setup/SetupCard'
import { ImportPage } from '@/features/imports/ImportPage'
import { ImportsPage } from '@/features/imports/ImportsPage'
import { LedgerPage } from '@/features/imports/LedgerPage'
import { PhotoReview } from '@/features/imports/PhotoReview'
import { NotCachedError } from '@/features/sync/cache'
import { useWorkspace } from '@/features/workspace/context'
import { FullPageSpinner, WorkspaceLayout } from '@/features/workspace/WorkspaceLayout'

// Route-level code splitting keeps the first load light on low-end phones (spec section 12).
const TablesIndex = lazy(() => import('@/features/tables/TablesIndex').then((m) => ({ default: m.TablesIndex })))
const TableView = lazy(() => import('@/features/tables/TableView').then((m) => ({ default: m.TableView })))
const RulesPage = lazy(() => import('@/features/tables/RulesPage').then((m) => ({ default: m.RulesPage })))
const StructurePage = lazy(() => import('@/features/tables/StructurePage').then((m) => ({ default: m.StructurePage })))
const RecordPage = lazy(() => import('@/features/records/RecordPage').then((m) => ({ default: m.RecordPage })))
const FormsIndex = lazy(() => import('@/features/forms/pages').then((m) => ({ default: m.FormsIndex })))
const NewRecordPage = lazy(() => import('@/features/forms/pages').then((m) => ({ default: m.NewRecordPage })))
const EditRecordPage = lazy(() => import('@/features/forms/pages').then((m) => ({ default: m.EditRecordPage })))
const SignupPage = lazy(() => import('@/features/auth/AccountPages').then((m) => ({ default: m.SignupPage })))
const VerifyEmailPage = lazy(() => import('@/features/auth/AccountPages').then((m) => ({ default: m.VerifyEmailPage })))
const ForgotPasswordPage = lazy(() => import('@/features/auth/AccountPages').then((m) => ({ default: m.ForgotPasswordPage })))
const ResetPasswordPage = lazy(() => import('@/features/auth/AccountPages').then((m) => ({ default: m.ResetPasswordPage })))
const StartPage = lazy(() => import('@/features/setup/StartPage').then((m) => ({ default: m.StartPage })))
const SetupWizard = lazy(() => import('@/features/setup/SetupWizard').then((m) => ({ default: m.SetupWizard })))
const Building = lazy(() => import('@/features/setup/Building').then((m) => ({ default: m.Building })))
const ReviewPage = lazy(() => import('@/features/setup/ReviewPage').then((m) => ({ default: m.ReviewPage })))
const AskPage = lazy(() => import('@/features/ask/AskPage').then((m) => ({ default: m.AskPage })))
const ReportsIndex = lazy(() => import('@/features/reports/ReportsIndex').then((m) => ({ default: m.ReportsIndex })))
const ReportPage = lazy(() => import('@/features/reports/ReportPage').then((m) => ({ default: m.ReportPage })))
const DashboardPage = lazy(() => import('@/features/dashboards/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const NewReportPage = lazy(() => import('@/features/reports/ReportBuilder').then((m) => ({ default: m.NewReportPage })))
const EditReportPage = lazy(() => import('@/features/reports/ReportBuilder').then((m) => ({ default: m.EditReportPage })))
const SettingsPage = lazy(() => import('@/features/settings/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const SuggestionsPage = lazy(() => import('@/features/suggestions/SuggestionsPage').then((m) => ({ default: m.SuggestionsPage })))
const ActivityPage = lazy(() => import('@/features/activity/ActivityPage').then((m) => ({ default: m.ActivityPage })))
const InvitePage = lazy(() => import('@/features/settings/InvitePage').then((m) => ({ default: m.InvitePage })))
const ProviderCallbackPage = lazy(() => import('@/features/auth/AccountPages').then((m) => ({ default: m.ProviderCallbackPage })))
const WaitingToSync = lazy(() => import('@/features/sync/WaitingToSync').then((m) => ({ default: m.WaitingToSync })))

function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <FullPageSpinner />
  if (!user) return <Navigate to="/login" replace />
  return children
}

/** Screens that need a published structure. */
function RequireSchema() {
  const { ssd } = useWorkspace()
  if (!ssd) {
    return <SetupCard />
  }
  return (
    <Suspense fallback={null}>
      <Outlet />
    </Suspense>
  )
}

function FirstWorkspace() {
  const { user } = useAuth()
  const workspaces = useWorkspaces(user?.id)
  if (workspaces.isPending) return <FullPageSpinner />
  // An invitation opened before signing in (or signing up) is picked up here.
  const invite = localStorage.getItem('syntropy-invite')
  if (invite) return <Navigate to={`/invite/${invite}`} replace />
  const first = workspaces.data?.[0]
  if (first) return <Navigate to={`/w/${first.slug}/home`} replace />
  if (workspaces.error) {
    const offline = workspaces.error instanceof NotCachedError
    return (
      <div className="p-8">
        <EmptyState title={offline ? 'Needs a connection' : "We couldn't load your workspaces"}>
          {offline ? 'Open Syntropy once while online so it works offline next time.' : 'Try again in a moment.'}
        </EmptyState>
      </div>
    )
  }
  // A new account starts onboarding: name the business (spec section 16, step 2).
  return <Navigate to="/start" replace />
}

/** Setting up from files lives in onboarding; once the workspace is active, more files come in here. */
function Imports() {
  const { ssd } = useWorkspace()
  if (!ssd) {
    return <SetupCard />
  }
  return <ImportsPage />
}


const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  {
    element: (
      <Suspense fallback={<FullPageSpinner />}>
        <Outlet />
      </Suspense>
    ),
    children: [
      { path: '/signup', element: <SignupPage /> },
      { path: '/account/verify-email/:key', element: <VerifyEmailPage /> },
      { path: '/account/reset-password', element: <ForgotPasswordPage /> },
      { path: '/account/reset-password/:key', element: <ResetPasswordPage /> },
      { path: '/account/provider/callback', element: <ProviderCallbackPage /> },
      { path: '/invite/:token', element: <InvitePage /> },
    ],
  },
  {
    path: '/',
    element: (
      <RequireAuth>
        <Outlet />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <FirstWorkspace /> },
      {
        path: 'start',
        element: (
          <Suspense fallback={<FullPageSpinner />}>
            <StartPage />
          </Suspense>
        ),
      },
      {
        path: 'w/:slug',
        element: <WorkspaceLayout />,
        children: [
          { index: true, element: <Navigate to="home" replace /> },
          { path: 'home', element: <Home /> },
          {
            element: (
              <Suspense fallback={null}>
                <Outlet />
              </Suspense>
            ),
            children: [
              { path: 'setup', element: <SetupWizard /> },
              { path: 'building', element: <Building /> },
              { path: 'review', element: <ReviewPage /> },
            ],
          },
          {
            element: <RequireSchema />,
            children: [
              { path: 'tables', element: <TablesIndex /> },
              { path: 'tables/:tableKey', element: <TableView /> },
              { path: 'tables/:tableKey/new', element: <NewRecordPage /> },
              { path: 'tables/:tableKey/rules', element: <RulesPage /> },
              { path: 'tables/:tableKey/structure', element: <StructurePage /> },
              { path: 'tables/:tableKey/:recordId', element: <RecordPage /> },
              { path: 'tables/:tableKey/:recordId/edit', element: <EditRecordPage /> },
              { path: 'forms', element: <FormsIndex /> },
              { path: 'forms/:tableKey', element: <NewRecordPage /> },
              { path: 'sync', element: <WaitingToSync /> },
              { path: 'ask', element: <AskPage /> },
              { path: 'reports', element: <ReportsIndex /> },
              { path: 'reports/new', element: <NewReportPage /> },
              { path: 'reports/:reportId', element: <ReportPage /> },
              { path: 'reports/:reportId/edit', element: <EditReportPage /> },
              { path: 'dashboards/:dashboardId', element: <DashboardPage /> },
            ],
          },
          {
            path: 'suggestions',
            element: (
              <Suspense fallback={null}>
                <SuggestionsPage />
              </Suspense>
            ),
          },
          { path: 'imports', element: <Imports /> },
          { path: 'imports/ledgers/:pageId', element: <LedgerPage /> },
          { path: 'imports/photos/:batch', element: <PhotoReview /> },
          { path: 'imports/:importId', element: <ImportPage /> },
          {
            element: (
              <Suspense fallback={null}>
                <Outlet />
              </Suspense>
            ),
            children: [
              { path: 'activity', element: <ActivityPage /> },
              { path: 'settings/*', element: <SettingsPage /> },
            ],
          },
        ],
      },
      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
]

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // Offline reads fall back to the device cache; retrying a dead connection only delays that.
        retry: (count, error: unknown) => !isNetworkError(error) && !(error instanceof NotCachedError) && count < 2,
        refetchOnWindowFocus: false,
        networkMode: 'always',
      },
      mutations: { networkMode: 'always' },
    },
  })
}

const queryClient = makeQueryClient()
const router = createBrowserRouter(routes)

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  )
}
