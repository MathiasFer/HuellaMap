const NON_RETURN_ROUTES = new Set(['/login', '/oidc/callback'])

export function getSafeReturnTo(value: unknown, origin: string): string | undefined {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) return undefined

  try {
    const destination = new URL(value, origin)
    if (destination.origin !== origin || NON_RETURN_ROUTES.has(destination.pathname)) return undefined
    return `${destination.pathname}${destination.search}${destination.hash}`
  } catch {
    return undefined
  }
}
