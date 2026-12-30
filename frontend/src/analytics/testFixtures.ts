import type { AnalyticsDashboard } from '../api'

/** Unsigned synthetic JWT for interface tests only; services verify real tokens. */
export function fakeToken(claims: Record<string, unknown>): string {
  const encode = (value: unknown) => btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `${encode({ alg: 'none', typ: 'JWT' })}.${encode(claims)}.signature`
}

export const ORGANIZATION_TOKEN = fakeToken({ aud: ['reports-service', 'analytics-service'], realm_access: { roles: ['USER', 'ORGANIZATION'] } })
export const ADMIN_TOKEN = fakeToken({ aud: ['reports-service', 'analytics-service'], realm_access: { roles: ['ADMIN'] } })
export const USER_TOKEN = fakeToken({ aud: ['reports-service', 'analytics-service'], realm_access: { roles: ['USER'] } })
export const USER_WITHOUT_AUDIENCE = fakeToken({ aud: 'reports-service', realm_access: { roles: ['USER'] } })
export const TOKEN_WITHOUT_ROLE = fakeToken({ aud: ['reports-service', 'analytics-service'], realm_access: { roles: ['offline_access'] } })
export const ORGANIZATION_WITHOUT_AUDIENCE = fakeToken({ aud: 'reports-service', realm_access: { roles: ['ORGANIZATION'] } })

export const NOTICE = 'Las cifras describen los reportes registrados en HuellaMap. No son estadísticas oficiales.'

/** Contract-shaped dashboard with one withheld bucket, a withheld trend point and complete data. */
export function dashboardFixture(overrides: Partial<AnalyticsDashboard> = {}): AnalyticsDashboard {
  return {
    notice: NOTICE,
    filters: { from: '2026-10-01', to: '2026-12-31', timeZone: 'America/Guayaquil', type: null, species: null, locality: null },
    generatedAt: '2026-12-12T10:00:00Z',
    privacy: { suppressed: false, minimumGroupSize: 5, withheldValues: 2 },
    dataStatus: { complete: true, historyFromBeginning: true, currentIntegrity: true, openQuarantine: 0, minimalDataReports: 0, warnings: [] },
    data: {
      summary: {
        totalReports: 128,
        status: { active: 60, expiredWithoutClosure: 30, validityUnknown: null, closed: 38 },
        closuresByReason: { REUNITED: 21, ADOPTED: 9, EXPIRED: 8 },
        removedByModeration: 6,
        declaredResolution: { count: 30, rate: 0.234375 },
        resolutionTime: { sampleSize: 27, resolutionsWithoutTime: 3, minimumSample: 10, medianHours: 52.5, p90Hours: 300 },
        dataQuality: { fullDataReports: 128, minimalDataReports: 0, unclassifiedReports: 0, openQuarantine: 0, historyFromBeginning: true, currentIntegrity: true },
      },
      distributions: [
        { dimension: 'TYPE', total: 128, buckets: [
          { key: 'LOST', count: 70, percentage: 54.7 },
          { key: 'FOUND', count: 40, percentage: 31.3 },
          { key: 'SIGHTED', count: 18, percentage: 14.1 },
        ] },
        { dimension: 'SPECIES', total: 128, buckets: [
          { key: 'DOG', count: 90, percentage: 70.3 },
          { key: 'CAT', count: 38, percentage: 29.7 },
        ] },
        { dimension: 'STATUS', total: 128, buckets: [
          { key: 'ACTIVE', count: 60, percentage: 46.9 },
          { key: 'CLOSED', count: 38, percentage: 29.7 },
          { key: 'EXPIRED_WITHOUT_CLOSURE', count: 30, percentage: 23.4 },
        ] },
        { dimension: 'LOCALITY', total: 128, buckets: [
          { key: 'Quito', count: 100, percentage: 78.1 },
          { key: 'Cumbayá', count: null, percentage: null },
          { key: 'OTHER_LOCALITIES', count: 25, percentage: 19.5 },
        ] },
      ],
      trend: {
        granularity: 'MONTH',
        points: [
          { periodStart: '2026-10-01', created: 40, declaredResolutions: 8 },
          { periodStart: '2026-11-01', created: 44, declaredResolutions: null },
          { periodStart: '2026-12-01', created: 44, declaredResolutions: 12 },
        ],
        resolutionsWithoutTime: 3,
      },
    },
    ...overrides,
  }
}
