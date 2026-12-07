import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const oidc = vi.hoisted(() => ({
  signinRedirect: vi.fn(() => new Promise<void>(() => undefined)),
}))

vi.mock('oidc-client-ts', () => ({
  UserManager: class {
    signinRedirect = oidc.signinRedirect
  },
  WebStorageStateStore: vi.fn(),
}))

beforeEach(() => {
  vi.resetModules()
  oidc.signinRedirect.mockClear()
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
