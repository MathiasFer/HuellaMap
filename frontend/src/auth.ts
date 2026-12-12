import { UserManager, WebStorageStateStore } from 'oidc-client-ts'
import { getSafeReturnTo } from './auth/returnDestination'

const PENDING_SIGN_IN_KEY = 'huellamap.pendingSignIn'

export interface SignInRouteState {
  returnTo?: string
  createReport?: boolean
}

const isLocalDevelopment =
  import.meta.env.DEV &&
  (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')

const authority =
  import.meta.env.VITE_OIDC_AUTHORITY ||
  (isLocalDevelopment
    ? 'http://localhost:8180/auth/realms/huellamap'
    : `${window.location.origin}/auth/realms/huellamap`)

export const userManager = new UserManager({
  authority,
  client_id: import.meta.env.VITE_OIDC_CLIENT_ID || 'huellamap-web',
  redirect_uri: `${window.location.origin}/oidc/callback`,
  post_logout_redirect_uri: `${window.location.origin}/`,
  response_type: 'code',
  scope: 'openid profile email reports-service-audience',
  automaticSilentRenew: false,
  accessTokenExpiringNotificationTimeInSeconds: 10,
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
})

export function getAccountConsoleUrl(): string {
  return `${authority.replace(/\/+$/, '')}/account/`
}

let signInTask: Promise<void> | null = null
let signingOut = false
let silentRenewTask: Promise<Awaited<ReturnType<typeof userManager.signinSilent>>> | null = null

export function getPendingSignInState(): SignInRouteState {
  const stored = window.sessionStorage.getItem(PENDING_SIGN_IN_KEY)
  if (!stored) return {}
  let state: unknown
  try {
    state = JSON.parse(stored)
  } catch {
    return {}
  }
  if (!state || typeof state !== 'object') return {}
  const returnTo = 'returnTo' in state
    ? getSafeReturnTo(state.returnTo, window.location.origin)
    : undefined
  const createReport = 'createReport' in state && state.createReport === true
  return { returnTo, createReport }
}

export function clearPendingSignInState(): void {
  window.sessionStorage.removeItem(PENDING_SIGN_IN_KEY)
}

function renewSilently(): Promise<Awaited<ReturnType<typeof userManager.signinSilent>>> {
  if (signingOut) return Promise.resolve(null)
  if (!silentRenewTask) {
    silentRenewTask = (async () => {
      const stored = await userManager.getUser()
      if (!stored) return null
      if (stored.refresh_token) {
        try {
          const renewed = await userManager.signinSilent()
          if (renewed?.access_token && !renewed.expired) return renewed
        } catch {
          // A failed exchange may already have consumed the rotating refresh token.
        }
      }
      await userManager.removeUser()
      return null
    })().finally(() => {
      silentRenewTask = null
    })
  }
  return silentRenewTask
}

// Use the OIDC timers, but share refresh with requests that need a token immediately.
const renewOnTokenEvent = () => { void renewSilently().catch(() => undefined) }
userManager.events.addAccessTokenExpiring(renewOnTokenEvent)
userManager.events.addAccessTokenExpired(renewOnTokenEvent)

export async function restoreSession(): Promise<Awaited<ReturnType<typeof userManager.getUser>>> {
  const stored = await userManager.getUser()
  return stored?.expired ? renewSilently() : stored
}

export async function getAccessToken(): Promise<string> {
  try {
    const user = await restoreSession()
    if (user?.access_token && !user.expired && !signingOut) return user.access_token
  } catch {
    // The calling page handles an expired or temporarily unavailable session.
  }
  throw new Error('Tu sesión expiró. Inicia sesión nuevamente para continuar.')
}

export async function getOptionalAccessToken(): Promise<string | null> {
  try {
    const user = await userManager.getUser()
    if (signingOut || !user || user.expired || !user.access_token) {
      return null
    }
    return user.access_token
  } catch {
    return null
  }
}

/**
 * Starts Authorization Code + PKCE. extraScopes requests optional client scopes on top of the
 * defaults, for example the analytics-service audience; the refresh token keeps the granted scope.
 */
export function signIn(
  returnTo?: string,
  routeState?: { createReport?: boolean },
  extraScopes: string[] = [],
): Promise<void> {
  if (signInTask) return signInTask

  signInTask = (async () => {
    try {
      const safeReturnTo = getSafeReturnTo(returnTo, window.location.origin)
      const safeRouteState = routeState?.createReport === true ? { createReport: true } : undefined
      const state = safeReturnTo || safeRouteState
        ? {
          ...(safeReturnTo ? { returnTo: safeReturnTo } : {}),
          ...(safeRouteState ? { routeState: safeRouteState } : {}),
        }
        : undefined
      const bytes = new Uint8Array(32)
      window.crypto.getRandomValues(bytes)
      const nonce = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
      window.sessionStorage.setItem(PENDING_SIGN_IN_KEY, JSON.stringify({
        returnTo: safeReturnTo,
        createReport: safeRouteState?.createReport === true,
      }))
      const scopes = extraScopes.filter((scope) => /^[\w.:-]+$/.test(scope))
      const scope = scopes.length ? [userManager.settings.scope, ...scopes].join(' ') : undefined
      await userManager.signinRedirect({ nonce, state, ...(scope ? { scope } : {}) })
    } catch (cause) {
      signInTask = null
      throw cause
    }
  })()
  return signInTask
}

export async function signOut(): Promise<void> {
  signingOut = true
  try {
    await silentRenewTask?.catch(() => undefined)
    await userManager.signoutRedirect()
  } catch (cause) {
    signingOut = false
    throw cause
  }
}
