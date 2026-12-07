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
  automaticSilentRenew: true,
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
})

let signInTask: Promise<void> | null = null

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

export async function getAccessToken(): Promise<string> {
  let user = await userManager.getUser()
  if (!user || user.expired) {
    user = await userManager.signinSilent()
  }
  if (!user?.access_token) {
    throw new Error('Tu sesión expiró. Inicia sesión nuevamente para continuar.')
  }
  return user.access_token
}

export async function getOptionalAccessToken(): Promise<string | null> {
  try {
    const user = await userManager.getUser()
    if (!user || user.expired || !user.access_token) {
      return null
    }
    return user.access_token
  } catch {
    return null
  }
}

export function signIn(returnTo?: string, routeState?: { createReport?: boolean }): Promise<void> {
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
      await userManager.signinRedirect({ nonce, state })
    } catch (cause) {
      signInTask = null
      throw cause
    }
  })()
  return signInTask
}

export function signOut(): Promise<void> {
  return userManager.signoutRedirect()
}
