import type { RouteObject } from 'react-router-dom'
import MainLayout from './components/MainLayout'
import RequireAuth from './auth/RequireAuth'
import DashboardPage from './pages/DashboardPage'
import LandingPage from './pages/LandingPage'
import { LoginPage, NotFoundPage, OidcCallbackPage } from './pages/AuthPages'
import ReportDetailPage from './pages/ReportDetailPage'
import ReportsPage from './pages/ReportsPage'
import MapPage from './pages/MapPage'
import AnalyticsPage from './pages/AnalyticsPage'
import OrganizationsPage from './pages/OrganizationsPage'
import OrganizationPage from './pages/OrganizationPage'
import AdminOrganizationsPage from './pages/AdminOrganizationsPage'
import AdminCollectionsPage from './pages/AdminCollectionsPage'
import AdminExternalPostsPage from './pages/AdminExternalPostsPage'
import AdminExternalPostPage from './pages/AdminExternalPostPage'

export const appRoutes: RouteObject[] = [
  { path: '/oidc/callback', element: <OidcCallbackPage /> },
  {
    element: <MainLayout />,
    children: [
      { index: true, element: <LandingPage /> },
      { path: 'reports', element: <ReportsPage /> },
      { path: 'reports/:id', element: <ReportDetailPage /> },
      { path: 'map', element: <MapPage /> },
      { path: 'login', element: <LoginPage /> },
      { path: 'dashboard', element: <RequireAuth><DashboardPage /></RequireAuth> },
      { path: 'analytics', element: <RequireAuth><AnalyticsPage /></RequireAuth> },
      { path: 'organizations', element: <RequireAuth><OrganizationsPage /></RequireAuth> },
      { path: 'organizations/:id', element: <RequireAuth><OrganizationPage /></RequireAuth> },
      { path: 'admin/organizations', element: <RequireAuth><AdminOrganizationsPage /></RequireAuth> },
      { path: 'admin/collections', element: <RequireAuth><AdminCollectionsPage /></RequireAuth> },
      { path: 'admin/external-posts', element: <RequireAuth><AdminExternalPostsPage /></RequireAuth> },
      { path: 'admin/external-posts/:postId', element: <RequireAuth><AdminExternalPostPage /></RequireAuth> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]
