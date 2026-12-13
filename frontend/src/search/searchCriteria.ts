import type { ReportType, SearchReportItem, Sex, Species } from '../api'

// Search state lives in the URL so that results can be shared, bookmarked and restored with the
// browser history. Values outside the Search contract are dropped instead of being sent.

export type SearchSort = 'RELEVANCE' | 'NEWEST' | 'OLDEST' | 'EXPIRING_SOON' | 'DISTANCE'

export interface SearchCenter {
  latitude: number
  longitude: number
}

export interface SearchCriteria {
  q: string
  types: ReportType[]
  species: Species[]
  sexes: Sex[]
  breed: string
  colors: string[]
  locality: string
  animalSize: string
  ageRange: string
  center: SearchCenter | null
  radiusMeters: number
  sort: SearchSort | null
  page: number
}

export const REPORT_TYPES: readonly ReportType[] = ['LOST', 'SIGHTED', 'FOUND', 'ADOPTION']
export const SPECIES: readonly Species[] = ['DOG', 'CAT', 'OTHER']
export const SEXES: readonly Sex[] = ['MALE', 'FEMALE', 'UNKNOWN']
export const SEARCH_SORTS: readonly SearchSort[] = ['RELEVANCE', 'NEWEST', 'OLDEST', 'EXPIRING_SOON', 'DISTANCE']
export const RADIUS_OPTIONS_METERS: readonly number[] = [1000, 2000, 5000, 10000, 25000, 50000, 100000]
export const DEFAULT_RADIUS_METERS = 5000
export const MIN_RADIUS_METERS = 1
export const MAX_RADIUS_METERS = 100000
export const SEARCH_PAGE_SIZE = 20
export const MAX_COLORS = 5
const MAX_TEXT_LENGTH = 100
const MAX_PAGE = 10000

export const EMPTY_CRITERIA: SearchCriteria = {
  q: '',
  types: [],
  species: [],
  sexes: [],
  breed: '',
  colors: [],
  locality: '',
  animalSize: '',
  ageRange: '',
  center: null,
  radiusMeters: DEFAULT_RADIUS_METERS,
  sort: null,
  page: 0,
}

function text(value: string | null): string {
  return (value ?? '').trim().slice(0, MAX_TEXT_LENGTH)
}

function enumValues<T extends string>(values: string[], allowed: readonly T[]): T[] {
  const result: T[] = []
  for (const value of values) {
    if ((allowed as readonly string[]).includes(value) && !result.includes(value as T)) {
      result.push(value as T)
    }
  }
  return result
}

function finiteNumber(value: string | null): number | null {
  if (value === null || value.trim() === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function parseColors(values: string[]): string[] {
  const colors: string[] = []
  for (const value of values.flatMap((item) => item.split(','))) {
    const color = value.trim().slice(0, 32)
    if (color && !colors.some((existing) => existing.toLowerCase() === color.toLowerCase())) {
      colors.push(color)
    }
  }
  return colors.slice(0, MAX_COLORS)
}

export function parseColorInput(value: string): string[] {
  return parseColors([value])
}

function parseCenter(params: URLSearchParams): SearchCenter | null {
  const latitude = finiteNumber(params.get('lat'))
  const longitude = finiteNumber(params.get('lng'))
  if (latitude === null || longitude === null) return null
  if (latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return null
  return approximateCenter({ latitude, longitude })
}

/**
 * Rounds a search centre to 3 decimals (about 110 m), the same precision as public report
 * coordinates, so a shared search URL or request never carries the user's precise location.
 */
export function approximateCenter(center: SearchCenter): SearchCenter {
  const round = (value: number) => Math.round(value * 1000) / 1000 || 0
  return { latitude: round(center.latitude), longitude: round(center.longitude) }
}

function parseRadius(value: string | null): number {
  const radius = finiteNumber(value)
  if (radius === null) return DEFAULT_RADIUS_METERS
  return Math.min(MAX_RADIUS_METERS, Math.max(MIN_RADIUS_METERS, Math.round(radius)))
}

/** Reads search criteria from the page URL, discarding anything the Search API would reject. */
export function parseSearchParams(params: URLSearchParams): SearchCriteria {
  const center = parseCenter(params)
  const requestedSort = enumValues([params.get('sort') ?? ''], SEARCH_SORTS)[0] ?? null
  const page = finiteNumber(params.get('page'))
  return {
    q: text(params.get('q')),
    types: enumValues(params.getAll('type'), REPORT_TYPES),
    species: enumValues(params.getAll('species'), SPECIES),
    sexes: enumValues(params.getAll('sex'), SEXES),
    breed: text(params.get('breed')),
    colors: parseColors(params.getAll('color')),
    locality: text(params.get('locality')),
    animalSize: text(params.get('animalSize')),
    ageRange: text(params.get('ageRange')),
    center,
    radiusMeters: parseRadius(params.get('radius')),
    sort: requestedSort === 'DISTANCE' && !center ? null : requestedSort,
    page: page === null ? 0 : Math.min(MAX_PAGE, Math.max(0, Math.trunc(page))),
  }
}

function appendAll(params: URLSearchParams, name: string, values: readonly string[]) {
  for (const value of values) params.append(name, value)
}

function appendText(params: URLSearchParams, name: string, value: string) {
  if (value.trim()) params.set(name, value.trim())
}

/** Serializes criteria for the page URL. Defaults are omitted to keep shared links short. */
export function toSearchParams(criteria: SearchCriteria): URLSearchParams {
  const params = new URLSearchParams()
  appendText(params, 'q', criteria.q)
  appendAll(params, 'type', criteria.types)
  appendAll(params, 'species', criteria.species)
  appendAll(params, 'sex', criteria.sexes)
  appendText(params, 'breed', criteria.breed)
  appendAll(params, 'color', criteria.colors)
  appendText(params, 'locality', criteria.locality)
  appendText(params, 'animalSize', criteria.animalSize)
  appendText(params, 'ageRange', criteria.ageRange)
  if (criteria.center) {
    const center = approximateCenter(criteria.center)
    params.set('lat', String(center.latitude))
    params.set('lng', String(center.longitude))
    if (criteria.radiusMeters !== DEFAULT_RADIUS_METERS) params.set('radius', String(criteria.radiusMeters))
  }
  const sort = effectiveSort(criteria)
  if (criteria.sort && sort === criteria.sort) params.set('sort', sort)
  if (criteria.page > 0) params.set('page', String(criteria.page))
  return params
}

/** The sort the Search API applies: DISTANCE needs a centre, and the default depends on q. */
export function effectiveSort(criteria: SearchCriteria): SearchSort {
  if (criteria.sort === 'DISTANCE' && !criteria.center) return criteria.q.trim() ? 'RELEVANCE' : 'NEWEST'
  return criteria.sort ?? (criteria.q.trim() ? 'RELEVANCE' : 'NEWEST')
}

export function availableSorts(criteria: SearchCriteria): SearchSort[] {
  return SEARCH_SORTS.filter((sort) => sort !== 'DISTANCE' || criteria.center !== null)
}

/** Builds the query string of GET /api/search/reports for the given criteria. */
export function toApiQuery(criteria: SearchCriteria, size = SEARCH_PAGE_SIZE): URLSearchParams {
  const params = new URLSearchParams()
  appendText(params, 'q', criteria.q)
  appendAll(params, 'type', criteria.types)
  appendAll(params, 'species', criteria.species)
  appendAll(params, 'sex', criteria.sexes)
  appendText(params, 'breed', criteria.breed)
  appendAll(params, 'color', criteria.colors)
  appendText(params, 'locality', criteria.locality)
  appendText(params, 'animalSize', criteria.animalSize)
  appendText(params, 'ageRange', criteria.ageRange)
  if (criteria.center) {
    const center = approximateCenter(criteria.center)
    params.set('nearLatitude', String(center.latitude))
    params.set('nearLongitude', String(center.longitude))
    params.set('radiusMeters', String(criteria.radiusMeters))
  }
  params.set('sort', effectiveSort(criteria))
  params.set('page', String(criteria.page))
  params.set('size', String(Math.min(50, Math.max(1, size))))
  return params
}

export function hasActiveFilters(criteria: SearchCriteria): boolean {
  return Boolean(
    criteria.q || criteria.types.length || criteria.species.length || criteria.sexes.length
    || criteria.breed || criteria.colors.length || criteria.locality || criteria.animalSize
    || criteria.ageRange || criteria.center,
  )
}

export function sortLabel(sort: SearchSort): string {
  if (sort === 'RELEVANCE') return 'Más relevantes'
  if (sort === 'NEWEST') return 'Más recientes'
  if (sort === 'OLDEST') return 'Más antiguos'
  if (sort === 'EXPIRING_SOON') return 'Próximos a vencer'
  return 'Más cercanos'
}

export function formatRadius(meters: number): string {
  return meters >= 1000 ? `${(meters / 1000).toLocaleString('es-EC')} km` : `${meters} m`
}

export function formatDistance(meters: number): string {
  if (meters < 1000) return `a ${Math.max(10, Math.round(meters / 10) * 10)} m`
  return `a ${(Math.round(meters / 100) / 10).toLocaleString('es-EC')} km`
}

/** Results that carry the public approximate coordinates returned by Search. */
export function mappableResults(items: SearchReportItem[]): SearchReportItem[] {
  return items.filter((item) => Number.isFinite(item.latitude) && Number.isFinite(item.longitude))
}
