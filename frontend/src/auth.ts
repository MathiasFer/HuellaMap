import { UserManager, WebStorageStateStore } from 'oidc-client-ts'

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

export function signIn(): Promise<void> {
  const bytes = new Uint8Array(32)
  window.crypto.getRandomValues(bytes)
  const nonce = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return userManager.signinRedirect({ nonce })
}

export function signOut(): Promise<void> {
  return userManager.signoutRedirect()
}
