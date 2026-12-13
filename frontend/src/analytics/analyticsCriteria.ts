import type { AnalyticsGranularity, ReportType, Species } from '../api'

/**
 * Dashboard filters kept in the URL. The range is always whole calendar months (YYYY-MM); an
 * absent range lets the service apply its default window, and the page shows the range the
 * service actually used. Type, species and locality are single-valued by privacy design.
 */
export interface AnalyticsCriteria {
  fromMonth: string | null
  toMonth: string | null
  granularity: AnalyticsGranularity
  type: ReportType | null
  species: Species | null
  locality: string
}

export const GRANULARITIES: AnalyticsGranularity[] = ['DAY', 'WEEK', 'MONTH']
export const ANALYTICS_TYPES: ReportType[] = ['LOST', 'SIGHTED', 'FOUND', 'ADOPTION']
export const ANALYTICS_SPECIES: Species[] = ['DOG', 'CAT', 'OTHER']
/** The service limits a range to 3 × 366 days; 36 whole months always fit. */
export const MAX_RANGE_MONTHS = 36
export const MAX_LOCALITY_LENGTH = 100

export const DEFAULT_ANALYTICS_CRITERIA: AnalyticsCriteria = {
  fromMonth: null,
  toMonth: null,
  granularity: 'WEEK',
  type: null,
  species: null,
  locality: '',
}

const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/

function month(value: string | null): string | null {
  return value && MONTH.test(value) ? value : null
}

function oneOf<T extends string>(value: string | null, allowed: readonly T[]): T | null {
  return value && (allowed as readonly string[]).includes(value) ? value as T : null
}

export function parseAnalyticsParams(params: URLSearchParams): AnalyticsCriteria {
  return {
    fromMonth: month(params.get('from')),
    toMonth: month(params.get('to')),
    granularity: oneOf(params.get('granularity'), GRANULARITIES) ?? 'WEEK',
    type: oneOf(params.get('type'), ANALYTICS_TYPES),
    species: oneOf(params.get('species'), ANALYTICS_SPECIES),
    locality: (params.get('locality') ?? '').trim().slice(0, MAX_LOCALITY_LENGTH),
  }
}

export function toAnalyticsParams(criteria: AnalyticsCriteria): URLSearchParams {
  const params = new URLSearchParams()
  if (criteria.fromMonth) params.set('from', criteria.fromMonth)
  if (criteria.toMonth) params.set('to', criteria.toMonth)
  if (criteria.granularity !== 'WEEK') params.set('granularity', criteria.granularity)
  if (criteria.type) params.set('type', criteria.type)
  if (criteria.species) params.set('species', criteria.species)
  if (criteria.locality.trim()) params.set('locality', criteria.locality.trim())
  return params
}

/** First day of a YYYY-MM month. */
export function monthStart(value: string): string {
  return `${value}-01`
}

/** Last day of a YYYY-MM month. */
export function monthEnd(value: string): string {
  const [year, monthNumber] = value.split('-').map(Number)
  const day = new Date(Date.UTC(year!, monthNumber!, 0)).getUTCDate()
  return `${value}-${String(day).padStart(2, '0')}`
}

function monthIndex(value: string): number {
  const [year, monthNumber] = value.split('-').map(Number)
  return year! * 12 + monthNumber! - 1
}

/** Spanish validation message for the selected range, or an empty string when it is valid. */
export function rangeError(criteria: Pick<AnalyticsCriteria, 'fromMonth' | 'toMonth'>): string {
  const { fromMonth, toMonth } = criteria
  if (!fromMonth && !toMonth) return ''
  if (!fromMonth || !toMonth) return 'Elige el mes inicial y el mes final, o deja ambos vacíos para ver los últimos tres meses.'
  if (monthIndex(fromMonth) > monthIndex(toMonth)) return 'El mes inicial no puede ser posterior al mes final.'
  if (monthIndex(toMonth) - monthIndex(fromMonth) + 1 > MAX_RANGE_MONTHS) {
    return `El rango puede abarcar como máximo ${MAX_RANGE_MONTHS} meses.`
  }
  return ''
}

/** Query for GET /api/analytics/reports/dashboard. Only call with a valid range. */
export function toDashboardQuery(criteria: AnalyticsCriteria): URLSearchParams {
  const query = new URLSearchParams()
  query.set('granularity', criteria.granularity)
  if (criteria.fromMonth && criteria.toMonth) {
    query.set('from', monthStart(criteria.fromMonth))
    query.set('to', monthEnd(criteria.toMonth))
  }
  if (criteria.type) query.set('type', criteria.type)
  if (criteria.species) query.set('species', criteria.species)
  if (criteria.locality.trim()) query.set('locality', criteria.locality.trim())
  return query
}
