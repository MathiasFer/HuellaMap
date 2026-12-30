import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  DEFAULT_ANALYTICS_CRITERIA,
  monthEnd,
  parseAnalyticsParams,
  rangeError,
  toAnalyticsParams,
  toDashboardQuery,
} from './analyticsCriteria'
import { bucketLabel, formatCount, formatHours, formatPercentage, formatPeriod, formatRate, WITHHELD_LABEL } from './analyticsFormat'
import { canViewAnalytics, hasAnalyticsAudience, tokenAudiences, tokenRealmRoles } from '../auth/accessClaims'
import { ADMIN_TOKEN, dashboardFixture, fakeToken, ORGANIZATION_TOKEN, TOKEN_WITHOUT_ROLE, USER_TOKEN, USER_WITHOUT_AUDIENCE } from './testFixtures'
import { ApiError, getAnalyticsDashboard } from '../api'
import { getAccessToken } from '../auth'

vi.mock('../auth', () => ({
  getAccessToken: vi.fn(),
  getOptionalAccessToken: vi.fn(),
}))

describe('analytics criteria', () => {
  it('reads whole months and single-valued filters from the URL, dropping invalid values', () => {
    expect(parseAnalyticsParams(new URLSearchParams('from=2026-01&to=2026-06&granularity=MONTH&type=LOST&species=CAT&locality=%20Quito%20'))).toEqual({
      fromMonth: '2026-01', toMonth: '2026-06', granularity: 'MONTH', type: 'LOST', species: 'CAT', locality: 'Quito',
    })
    expect(parseAnalyticsParams(new URLSearchParams('from=2026-13&to=2026-06-15&granularity=YEAR&type=ANY&species=DOG&species=CAT'))).toEqual({
      ...DEFAULT_ANALYTICS_CRITERIA, species: 'DOG',
    })
  })

  it('maps months to the first and last calendar day, including leap years', () => {
    expect(monthEnd('2024-02')).toBe('2024-02-29')
    expect(monthEnd('2026-02')).toBe('2026-02-28')
    expect(monthEnd('2026-12')).toBe('2026-12-31')
    const query = toDashboardQuery({ ...DEFAULT_ANALYTICS_CRITERIA, fromMonth: '2026-01', toMonth: '2026-04', granularity: 'DAY', type: 'FOUND', locality: 'Cumbayá' })
    expect(Object.fromEntries(query)).toEqual({ granularity: 'DAY', from: '2026-01-01', to: '2026-04-30', type: 'FOUND', locality: 'Cumbayá' })
  })

  it('leaves the default window to the service when no range is chosen', () => {
    expect(Object.fromEntries(toDashboardQuery(DEFAULT_ANALYTICS_CRITERIA))).toEqual({ granularity: 'WEEK' })
    expect(toAnalyticsParams(DEFAULT_ANALYTICS_CRITERIA).toString()).toBe('')
  })

  it('validates the range in Spanish', () => {
    expect(rangeError({ fromMonth: null, toMonth: null })).toBe('')
    expect(rangeError({ fromMonth: '2026-01', toMonth: null })).toMatch(/mes inicial y el mes final/)
    expect(rangeError({ fromMonth: '2026-05', toMonth: '2026-01' })).toMatch(/no puede ser posterior/)
    expect(rangeError({ fromMonth: '2023-01', toMonth: '2025-12' })).toBe('')
    expect(rangeError({ fromMonth: '2023-01', toMonth: '2026-01' })).toMatch(/36 meses/)
  })
})

describe('analytics formatting', () => {
  it('never shows a withheld value as zero', () => {
    expect(formatCount(null)).toBe(WITHHELD_LABEL)
    expect(formatCount(undefined)).toBe(WITHHELD_LABEL)
    expect(formatCount(0)).toBe('0')
    expect(formatRate(null)).toBe(WITHHELD_LABEL)
    expect(formatPercentage(null)).toBe(WITHHELD_LABEL)
  })

  it('formats rates, percentages, durations and periods in Spanish', () => {
    expect(formatRate(0.234375)).toBe('23,4 %')
    expect(formatPercentage(54.7)).toBe('54,7 %')
    expect(formatHours(5.25)).toBe('5,3 h')
    expect(formatHours(72)).toBe('3 días')
    expect(formatHours(null)).toBe('Sin dato')
    expect(formatPeriod('2026-11-01', 'MONTH')).toBe('nov 2026')
    expect(formatPeriod('2026-11-09', 'WEEK')).toBe('9 nov')
  })

  it('labels buckets without naming merged localities', () => {
    expect(bucketLabel('LOCALITY', 'OTHER_LOCALITIES')).toBe('Otras localidades')
    expect(bucketLabel('TYPE', 'LOST')).toBe('Perdido')
    expect(bucketLabel('STATUS', 'EXPIRED_WITHOUT_CLOSURE')).toBe('Vencidos sin cierre')
    expect(bucketLabel('SEX', 'UNKNOWN')).toBe('Sin dato')
  })
})

describe('access claims', () => {
  it('reads realm roles and audiences from the access token', () => {
    expect(tokenRealmRoles(ORGANIZATION_TOKEN)).toEqual(['USER', 'ORGANIZATION'])
    expect(tokenAudiences(USER_WITHOUT_AUDIENCE)).toEqual(['reports-service'])
    expect(hasAnalyticsAudience(ADMIN_TOKEN)).toBe(true)
    expect(hasAnalyticsAudience(USER_WITHOUT_AUDIENCE)).toBe(false)
  })

  it('offers analytics to the three roles and to nobody else', () => {
    expect(canViewAnalytics(ADMIN_TOKEN)).toBe(true)
    expect(canViewAnalytics(ORGANIZATION_TOKEN)).toBe(true)
    expect(canViewAnalytics(USER_TOKEN)).toBe(true)
    expect(canViewAnalytics(TOKEN_WITHOUT_ROLE)).toBe(false)
    expect(canViewAnalytics(fakeToken({ realm_access: { roles: 'ADMIN' } }))).toBe(false)
    expect(canViewAnalytics('not-a-jwt')).toBe(false)
    expect(canViewAnalytics(undefined)).toBe(false)
  })
})

describe('analytics API client', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
    vi.mocked(getAccessToken).mockResolvedValue('session-token')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it('sends the session bearer token to the dashboard route', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(dashboardFixture()), { status: 200 }))
    await getAnalyticsDashboard(new URLSearchParams('granularity=MONTH'))
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe('/api/analytics/reports/dashboard?granularity=MONTH')
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer session-token')
  })

  it('uses the configured HTTPS gateway base URL', async () => {
    vi.stubEnv('VITE_ANALYTICS_API_BASE_URL', 'https://gateway.example/pilot')
    fetchMock.mockResolvedValue(new Response(JSON.stringify(dashboardFixture()), { status: 200 }))
    await getAnalyticsDashboard(new URLSearchParams())
    expect(fetchMock.mock.calls[0]![0]).toBe('https://gateway.example/pilot/api/analytics/reports/dashboard?')
  })

  it('accepts a suppressed response without data but rejects a malformed one', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(dashboardFixture({ privacy: { suppressed: true, minimumGroupSize: 5, withheldValues: 0 }, data: null })), { status: 200 }))
    await expect(getAnalyticsDashboard(new URLSearchParams())).resolves.toMatchObject({ data: null })
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(dashboardFixture({ data: null })), { status: 200 }))
    await expect(getAnalyticsDashboard(new URLSearchParams())).rejects.toBeInstanceOf(ApiError)
  })

  it.each([400, 401, 403, 503])('surfaces HTTP %s as an ApiError', async (status) => {
    fetchMock.mockResolvedValue(new Response('{}', { status }))
    await expect(getAnalyticsDashboard(new URLSearchParams())).rejects.toMatchObject({ status })
  })
})
