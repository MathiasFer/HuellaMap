import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const oidc = vi.hoisted(() => ({
  signinRedirect: vi.fn(() => new Promise<void>(() => undefined)),
  getUser: vi.fn(),
  signinSilent: vi.fn(),
  removeUser: vi.fn(),
  addAccessTokenExpiring: vi.fn(),
  addAccessTokenExpired: vi.fn(),
}))

vi.mock('oidc-client-ts', () => ({
  UserManager: class {
    signinRedirect = oidc.signinRedirect
    getUser = oidc.getUser
    signinSilent = oidc.signinSilent
    removeUser = oidc.removeUser
    events = { addAccessTokenExpiring: oidc.addAccessTokenExpiring, addAccessTokenExpired: oidc.addAccessTokenExpired }
  },
  WebStorageStateStore: vi.fn(),
}))

beforeEach(() => {
  vi.resetModules()
  vi.stubEnv('VITE_OIDC_AUTHORITY', '')
  oidc.signinRedirect.mockClear()
  oidc.getUser.mockReset()
  oidc.signinSilent.mockReset()
  oidc.removeUser.mockReset()
  oidc.addAccessTokenExpiring.mockClear()
  oidc.addAccessTokenExpired.mockClear()
  oidc.getUser.mockResolvedValue(null)
  vi.stubGlobal('window', {
    location: { hostname: 'huellamap.example', origin: 'https://huellamap.example' },
    crypto: { getRandomValues: (bytes: Uint8Array) => bytes.fill(1) },
    sessionStorage: {
      getItem: vi.fn(() => null),
      setItem: vi.fn(),
      removeItem: vi.fn(),
    },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe('signIn', () => {
  it('starts only one OIDC redirect and keeps the safe return route', async () => {
    const { signIn } = await import('./auth')

    const first = signIn('/dashboard?tab=mine')
    const duplicate = signIn('//attacker.example')

    expect(duplicate).toBe(first)
    expect(oidc.signinRedirect).toHaveBeenCalledOnce()
    expect(oidc.signinRedirect).toHaveBeenCalledWith(expect.objectContaining({
      state: { returnTo: '/dashboard?tab=mine' },
    }))
  })
})

describe('getAccessToken', () => {
  it('uses a valid stored token without a silent renewal', async () => {
    oidc.getUser.mockResolvedValue({ expired: false, access_token: 'current-token' })
    const { getAccessToken } = await import('./auth')

    await expect(getAccessToken()).resolves.toBe('current-token')
    expect(oidc.signinSilent).not.toHaveBeenCalled()
  })

  it('shares one silent renewal across concurrent expired-token requests', async () => {
    oidc.getUser.mockResolvedValue({ expired: true, access_token: 'expired-token', refresh_token: 'test-refresh' })
    oidc.signinSilent.mockResolvedValue({ expired: false, access_token: 'renewed-token' })
    const { getAccessToken } = await import('./auth')

    const tokens = await Promise.all([getAccessToken(), getAccessToken()])

    expect(tokens).toEqual(['renewed-token', 'renewed-token'])
    expect(oidc.signinSilent).toHaveBeenCalledOnce()
  })

  it('shares timer and on-demand renewal of a rotating token', async () => {
    oidc.getUser.mockResolvedValue({ expired: true, access_token: 'old', refresh_token: 'test-refresh' })
    oidc.signinSilent.mockResolvedValue({ expired: false, access_token: 'new' })
    const { getAccessToken } = await import('./auth')
    oidc.addAccessTokenExpiring.mock.calls[0][0]()
    oidc.addAccessTokenExpired.mock.calls[0][0]()
    await expect(getAccessToken()).resolves.toBe('new')
    expect(oidc.signinSilent).toHaveBeenCalledOnce()
  })

  it('clears a rejected refresh and does not silently start a new login', async () => {
    oidc.getUser.mockResolvedValue({ expired: true, access_token: 'old', refresh_token: 'test-refresh' })
    oidc.removeUser.mockImplementation(async () => oidc.getUser.mockResolvedValue(null))
    oidc.signinSilent.mockRejectedValue({ error: 'invalid_grant' })
    const { getAccessToken, getOptionalAccessToken } = await import('./auth')
    await expect(getAccessToken()).rejects.toThrow('Tu sesión expiró')
    await expect(getAccessToken()).rejects.toThrow('Tu sesión expiró')
    await expect(getOptionalAccessToken()).resolves.toBeNull()
    expect(oidc.removeUser).toHaveBeenCalledOnce()
    expect(oidc.signinSilent).toHaveBeenCalledOnce()
    expect(oidc.signinRedirect).not.toHaveBeenCalled()
  })

  it('returns a Spanish session-expired message when renewal fails', async () => {
    oidc.getUser.mockResolvedValue({ expired: true, access_token: 'expired-token', refresh_token: 'test-refresh' })
    oidc.signinSilent.mockRejectedValue(new Error('technical refresh failure'))
    const { getAccessToken } = await import('./auth')

    await expect(getAccessToken()).rejects.toThrow(
      'Tu sesión expiró. Inicia sesión nuevamente para continuar.',
    )
  })
})

describe('getAccountConsoleUrl', () => {
  it('uses the configured authority and normalizes its trailing slash', async () => {
    vi.stubEnv('VITE_OIDC_AUTHORITY', 'https://identity.example/auth/realms/huellamap/')
    const { getAccountConsoleUrl } = await import('./auth')
    expect(getAccountConsoleUrl()).toBe('https://identity.example/auth/realms/huellamap/account/')
  })

  it('points to the Keycloak Account Console for the configured realm', async () => {
    const { getAccountConsoleUrl } = await import('./auth')

    expect(getAccountConsoleUrl()).toBe(
      'https://huellamap.example/auth/realms/huellamap/account/',
    )
  })
})
