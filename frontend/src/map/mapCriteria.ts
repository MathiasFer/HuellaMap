import type { MapBounds, ReportType, Species } from '../api'
import { REPORT_TYPES, SPECIES } from '../search/searchCriteria'

// The map state lives in the URL, so a view can be shared and is restored when coming back from a
// report. The position is rounded to three decimals, the precision of public report locations.

export type MapView = 'markers' | 'heat'

export interface MapCriteria {
  types: ReportType[]
  species: Species[]
  /** Publication days (YYYY-MM-DD) of reports that are active now; empty means no limit. */
  publishedFrom: string
  publishedTo: string
  view: MapView
}

export interface MapPosition {
  latitude: number
  longitude: number
  zoom: number
}

export interface MapViewport {
  bounds: MapBounds
  zoom: number
}

export const DEFAULT_POSITION: MapPosition = { latitude: -0.181, longitude: -78.468, zoom: 12 }
export const MIN_ZOOM = 3
export const MAX_ZOOM = 19
const MAX_LATITUDE = 85

function known<T extends string>(values: string[], allowed: readonly T[]): T[] {
  return allowed.filter((value) => values.includes(value))
}

function day(value: string | null): string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return ''
  const date = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(value) ? value : ''
}

function numberWithin(value: string | null, minimum: number, maximum: number): number | null {
  if (value === null || value.trim() === '') return null
  const parsed = Number(value)
  return parsed >= minimum && parsed <= maximum ? parsed : null
}

const round = (value: number, factor: number) => Math.round(value * factor) / factor || 0

export function parseMapCriteria(params: URLSearchParams): MapCriteria {
  return {
    types: known(params.getAll('type'), REPORT_TYPES),
    species: known(params.getAll('species'), SPECIES),
    publishedFrom: day(params.get('from')),
    publishedTo: day(params.get('to')),
    view: params.get('view') === 'heat' ? 'heat' : 'markers',
  }
}

export function parseMapPosition(params: URLSearchParams): MapPosition {
  const latitude = numberWithin(params.get('lat'), -MAX_LATITUDE, MAX_LATITUDE)
  const longitude = numberWithin(params.get('lng'), -180, 180)
  const zoom = numberWithin(params.get('zoom'), MIN_ZOOM, MAX_ZOOM)
  if (latitude === null || longitude === null) return DEFAULT_POSITION
  return { latitude: round(latitude, 1000), longitude: round(longitude, 1000), zoom: Math.round(zoom ?? DEFAULT_POSITION.zoom) }
}

/** The page URL with new filters; the position is kept. */
export function withCriteria(params: URLSearchParams, criteria: MapCriteria): URLSearchParams {
  const next = new URLSearchParams()
  for (const type of criteria.types) next.append('type', type)
  for (const species of criteria.species) next.append('species', species)
  if (criteria.publishedFrom) next.set('from', criteria.publishedFrom)
  if (criteria.publishedTo) next.set('to', criteria.publishedTo)
  if (criteria.view === 'heat') next.set('view', 'heat')
  for (const key of ['lat', 'lng', 'zoom']) {
    const value = params.get(key)
    if (value !== null) next.set(key, value)
  }
  return next
}

/** The page URL with a new position; the filters are kept. */
export function withPosition(params: URLSearchParams, position: MapPosition): URLSearchParams {
  const next = new URLSearchParams(params)
  next.set('lat', String(round(position.latitude, 1000)))
  next.set('lng', String(round(position.longitude, 1000)))
  next.set('zoom', String(position.zoom))
  return next
}

export function hasInvalidPeriod(criteria: MapCriteria): boolean {
  return Boolean(criteria.publishedFrom && criteria.publishedTo && criteria.publishedFrom > criteria.publishedTo)
}

export function toMapQuery(criteria: MapCriteria, { bounds, zoom }: MapViewport): URLSearchParams {
  const query = new URLSearchParams()
  const limit = (value: number, maximum: number) => Math.min(maximum, Math.max(-maximum, value))
  query.set('west', String(limit(Math.floor(bounds.west * 1e4) / 1e4, 180)))
  query.set('south', String(limit(Math.floor(bounds.south * 1e4) / 1e4, MAX_LATITUDE)))
  query.set('east', String(limit(Math.ceil(bounds.east * 1e4) / 1e4, 180)))
  query.set('north', String(limit(Math.ceil(bounds.north * 1e4) / 1e4, MAX_LATITUDE)))
  query.set('zoom', String(zoom))
  for (const type of criteria.types) query.append('type', type)
  for (const species of criteria.species) query.append('species', species)
  if (criteria.publishedFrom) query.set('publishedFrom', criteria.publishedFrom)
  if (criteria.publishedTo) query.set('publishedTo', criteria.publishedTo)
  return query
}

/** One hue from light to dark. Fixed limits, so a colour means the same after moving the map. */
export const DENSITY_STEPS: readonly { from: number; label: string; color: string }[] = [
  { from: 5, label: '5 a 9', color: '#f2b98c' },
  { from: 10, label: '10 a 24', color: '#dc8347' },
  { from: 25, label: '25 a 99', color: '#ad4f1d' },
  { from: 100, label: '100 o más', color: '#6b2a0c' },
]

export function densityColor(count: number): string {
  return (DENSITY_STEPS.findLast((step) => count >= step.from) ?? DENSITY_STEPS[0]!).color
}

export function countLabel(count: number): string {
  return `${count.toLocaleString('es-EC')} ${count === 1 ? 'reporte activo' : 'reportes activos'}`
}
