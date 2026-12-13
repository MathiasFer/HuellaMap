import { describe, expect, it, vi } from 'vitest'
import { matchRoutes, MemoryRouter } from 'react-router-dom'
import { renderToString } from 'react-dom/server'
import { AuthContext, type AuthContextValue } from './auth/AuthContext'
import RequireAuth from './auth/RequireAuth'
import MainLayout from './components/MainLayout'

vi.mock('./auth', () => ({
  restoreSession: vi.fn().mockResolvedValue(null),
  userManager: {
    events: { addUserLoaded: vi.fn(), addUserUnloaded: vi.fn(), removeUserLoaded: vi.fn(), removeUserUnloaded: vi.fn() },
    getUser: vi.fn(),
    signinCallback: vi.fn(),
  },
  signIn: vi.fn(),
  signOut: vi.fn(),
  getAccountConsoleUrl: () => 'https://identity.example/account/',
}))

import { appRoutes } from './appRoutes'

describe('application routes', () => {
  it.each([
    ['/', ''],
    ['/reports', 'reports'],
    ['/reports/report-123', 'reports/:id'],
    ['/dashboard', 'dashboard'],
    ['/oidc/callback', '/oidc/callback'],
  ])('matches %s to route %s', (url, routePath) => {
    const matches = matchRoutes(appRoutes, url)
    expect(matches?.some((match) => match.route.path === routePath || (routePath === '' && match.route.index))).toBe(true)
  })

  it('matches unknown paths to the not-found route', () => {
    const matches = matchRoutes(appRoutes, '/not-a-page')
    expect(matches?.some((match) => match.route.path === '*')).toBe(true)
  })

  it.each([true, false])('does not render protected content for an anonymous user while loading=%s', (loading) => {
    const auth: AuthContextValue = {
      user: null,
      loading,
      error: '',
      signingOut: false,
      setUser: () => undefined,
      setLoading: () => undefined,
      setError: () => undefined,
      setSigningOut: () => undefined,
    }
    const markup = renderToString(
      <AuthContext.Provider value={auth}>
        <MemoryRouter>
          <RequireAuth><p>Private dashboard data</p></RequireAuth>
        </MemoryRouter>
      </AuthContext.Provider>,
    )
    expect(markup).not.toContain('Private dashboard data')
  })

  it('shows an Account Console link for an authenticated user', () => {
    const auth: AuthContextValue = {
      user: { profile: { name: 'Ana' } } as unknown as AuthContextValue['user'],
      loading: false,
      error: '',
      signingOut: false,
      setUser: () => undefined,
      setLoading: () => undefined,
      setError: () => undefined,
      setSigningOut: () => undefined,
    }
    const markup = renderToString(
      <AuthContext.Provider value={auth}>
        <MemoryRouter>
          <MainLayout />
        </MemoryRouter>
      </AuthContext.Provider>,
    )
    expect(markup).toContain('Mi cuenta')
    expect(markup).toContain('https://identity.example/account/')
  })

  it('does not initiate a new login while the current user is signing out', () => {
    const auth: AuthContextValue = {
      user: null,
      loading: false,
      error: '',
      signingOut: true,
      setUser: () => undefined,
      setLoading: () => undefined,
      setError: () => undefined,
      setSigningOut: () => undefined,
    }
    const markup = renderToString(
      <AuthContext.Provider value={auth}>
        <MemoryRouter>
          <RequireAuth><p>Private dashboard data</p></RequireAuth>
        </MemoryRouter>
      </AuthContext.Provider>,
    )
    expect(markup).toContain('Cerrando sesión…')
    expect(markup).not.toContain('Private dashboard data')
  })
})
