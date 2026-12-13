import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, searchReports, serviceUrl } from './api'
import { getAccessToken, getOptionalAccessToken } from './auth'

vi.mock('./auth', () => ({
  getAccessToken: vi.fn(),
  getOptionalAccessToken: vi.fn(),
}))

const fetchMock = vi.fn<typeof fetch>()
const emptyPage = { items: [], page: 0, size: 20, totalElements: 0, totalPages: 0, sort: 'NEWEST' }

beforeEach(() => {
  fetchMock.mockReset()
  fetchMock.mockResolvedValue(new Response(JSON.stringify(emptyPage), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  vi.mocked(getAccessToken).mockResolvedValue('session-token')
  vi.mocked(getOptionalAccessToken).mockResolvedValue('session-token')
})

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('Search API client', () => {
  it('calls the public search route with repeated query keys and no bearer token', async () => {
    const query = new URLSearchParams()
    query.append('type', 'LOST')
    query.append('type', 'FOUND')
    query.set('q', 'perro café')
    await expect(searchReports(query)).resolves.toEqual(emptyPage)

    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('/api/search/reports?type=LOST&type=FOUND&q=perro+caf%C3%A9')
    expect(new Headers(init?.headers).has('Authorization')).toBe(false)
    expect(getAccessToken).not.toHaveBeenCalled()
    expect(getOptionalAccessToken).not.toHaveBeenCalled()
  })

  it('uses the configured HTTPS gateway base URL', async () => {
    vi.stubEnv('VITE_SEARCH_API_BASE_URL', 'https://gateway.example/pilot/')
    await searchReports(new URLSearchParams('page=0'))
    expect(fetchMock.mock.calls[0]![0]).toBe('https://gateway.example/pilot/api/search/reports?page=0')
  })

  it('passes the abort signal so superseded searches are cancelled', async () => {
    const controller = new AbortController()
    await searchReports(new URLSearchParams(), controller.signal)
    expect(fetchMock.mock.calls[0]![1]?.signal).toBe(controller.signal)
  })

  it.each([
    [400, 'Revisa los datos'],
    [503, 'no está disponible'],
  ])('maps HTTP %s to an ApiError without technical details', async (status, message) => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: 'stack trace' }), { status }))
    const error = await searchReports(new URLSearchParams()).catch((cause: unknown) => cause)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(status)
    expect((error as ApiError).message).toContain(message)
    expect((error as ApiError).message).not.toContain('stack trace')
  })

  it('reports a network failure as a retryable ApiError', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(searchReports(new URLSearchParams())).rejects.toMatchObject({ status: 0 })
  })

  it('rejects a response without an items array', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ page: 0 }), { status: 200 }))
    await expect(searchReports(new URLSearchParams())).rejects.toBeInstanceOf(ApiError)
  })
})

describe('service base URLs', () => {
  it('keeps same-origin paths when no base URL is configured', () => {
    expect(serviceUrl(undefined, '/api/search/reports')).toBe('/api/search/reports')
    expect(serviceUrl('  ', '/api/search/reports')).toBe('/api/search/reports')
  })

  it('allows HTTPS and loopback HTTP only', () => {
    expect(serviceUrl('https://gw.example/pilot', '/x')).toBe('https://gw.example/pilot/x')
    expect(serviceUrl('http://localhost:8484', '/x')).toBe('http://localhost:8484/x')
    expect(() => serviceUrl('http://gw.example', '/x')).toThrow()
    expect(() => serviceUrl('javascript:alert(1)', '/x')).toThrow()
  })
})
