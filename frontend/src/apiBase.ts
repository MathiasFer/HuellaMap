/**
 * Base URL of a service route. Empty means same origin (local proxy or path routing on the public
 * host). In QA the new services are reached through the API Gateway stage URL, which is set at
 * build time with VITE_SEARCH_API_BASE_URL and VITE_ANALYTICS_API_BASE_URL.
 */
export function serviceUrl(baseUrl: string | undefined, path: string): string {
  const base = (baseUrl ?? '').trim().replace(/\/+$/, '')
  if (!base) return path
  if (!/^https:\/\//i.test(base) && !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/i.test(base)) {
    throw new Error('Service base URLs must use HTTPS outside local development.')
  }
  return `${base}${path}`
}

/**
 * Resolves an API path against VITE_API_BASE_URL. Empty keeps same-origin paths (web, and the
 * Windows app whose main process forwards them); Android uses the absolute HTTPS gateway origin.
 */
export function apiUrl(path: string): string {
  return path.startsWith('/') ? serviceUrl(import.meta.env.VITE_API_BASE_URL, path) : path
}
