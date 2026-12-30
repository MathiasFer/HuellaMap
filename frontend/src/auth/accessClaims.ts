/**
 * Reads claims from the access token to decide what the interface offers. These are hints only:
 * the token signature is not verified here, and every service authorizes each request itself.
 */

export const ANALYTICS_ROLES = ['USER', 'ORGANIZATION', 'ADMIN'] as const
export const ANALYTICS_AUDIENCE = 'analytics-service'
/** Optional Keycloak client scope that adds the analytics-service audience (HM-44). */
export const ANALYTICS_SCOPE: string = import.meta.env.VITE_ANALYTICS_OIDC_SCOPE || 'analytics-service-audience'

export const ORGANIZATION_AUDIENCE = 'organization-service'
/** Optional Keycloak client scope that adds the organization-service audience (HM-68). */
export const ORGANIZATION_SCOPE: string = import.meta.env.VITE_ORGANIZATION_OIDC_SCOPE || 'organization-service-audience'

function decodePayload(token: string | null | undefined): Record<string, unknown> | null {
  if (!token) return null
  const part = token.split('.')[1]
  if (!part) return null
  try {
    const base64 = part.replace(/-/g, '+').replace(/_/g, '/').padEnd(Math.ceil(part.length / 4) * 4, '=')
    const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0))
    const payload: unknown = JSON.parse(new TextDecoder().decode(bytes))
    return payload && typeof payload === 'object' ? payload as Record<string, unknown> : null
  } catch {
    return null
  }
}

/** Keycloak realm roles (realm_access.roles). */
export function tokenRealmRoles(token: string | null | undefined): string[] {
  const access = decodePayload(token)?.realm_access
  if (!access || typeof access !== 'object') return []
  const roles = (access as { roles?: unknown }).roles
  return Array.isArray(roles) ? roles.filter((role): role is string => typeof role === 'string') : []
}

export function tokenAudiences(token: string | null | undefined): string[] {
  const audience = decodePayload(token)?.aud
  if (typeof audience === 'string') return [audience]
  return Array.isArray(audience) ? audience.filter((value): value is string => typeof value === 'string') : []
}

export function canViewAnalytics(token: string | null | undefined): boolean {
  const roles = tokenRealmRoles(token)
  return ANALYTICS_ROLES.some((role) => roles.includes(role))
}

export function hasAnalyticsAudience(token: string | null | undefined): boolean {
  return tokenAudiences(token).includes(ANALYTICS_AUDIENCE)
}

export function hasOrganizationAudience(token: string | null | undefined): boolean {
  return tokenAudiences(token).includes(ORGANIZATION_AUDIENCE)
}

export function isAdmin(token: string | null | undefined): boolean {
  return tokenRealmRoles(token).includes('ADMIN')
}

export function isOrganizationAccount(token: string | null | undefined): boolean {
  return tokenRealmRoles(token).includes('ORGANIZATION')
}

/** Optional scopes for the next sign-in: the needed one and those already granted, which a new session would lose. */
export function scopesWith(token: string | null | undefined, needed: string): string[] {
  const granted = [
    ...(hasAnalyticsAudience(token) ? [ANALYTICS_SCOPE] : []),
    ...(hasOrganizationAudience(token) ? [ORGANIZATION_SCOPE] : []),
  ]
  return [...new Set([...granted, needed])]
}
