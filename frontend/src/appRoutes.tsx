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
      { path: '*', element: <NotFoundPage /> },
    ],
  },
]
