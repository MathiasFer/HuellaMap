import { describe, expect, it } from 'vitest'
import {
  availableSorts,
  DEFAULT_RADIUS_METERS,
  EMPTY_CRITERIA,
  effectiveSort,
  formatDistance,
  formatRadius,
  hasActiveFilters,
  mappableResults,
  parseColorInput,
  parseSearchParams,
  toApiQuery,
  toSearchParams,
  type SearchCriteria,
} from './searchCriteria'
import type { SearchReportItem } from '../api'

const QUITO = { latitude: -0.1807, longitude: -78.4678 }

describe('search criteria parsing', () => {
  it('reads every supported filter from the URL and drops unsupported values', () => {
    const criteria = parseSearchParams(new URLSearchParams(
      'q=labrador&type=LOST&type=FOUND&type=BOGUS&species=DOG&sex=FEMALE&sex=FEMALE'
      + '&breed=Labrador&color=caf%C3%A9&color=blanco&locality=Quito&animalSize=Grande&ageRange=Adulto&page=2',
    ))
    expect(criteria).toMatchObject({
      q: 'labrador',
      types: ['LOST', 'FOUND'],
      species: ['DOG'],
      sexes: ['FEMALE'],
      breed: 'Labrador',
      colors: ['café', 'blanco'],
      locality: 'Quito',
      animalSize: 'Grande',
      ageRange: 'Adulto',
      page: 2,
      center: null,
    })
  })

  it('accepts a centre only with both valid coordinates and clamps the radius', () => {
    expect(parseSearchParams(new URLSearchParams('lat=-0.18')).center).toBeNull()
    expect(parseSearchParams(new URLSearchParams('lat=95&lng=-78')).center).toBeNull()
    const near = parseSearchParams(new URLSearchParams('lat=-0.18&lng=-78.46&radius=500000'))
    expect(near.center).toEqual({ latitude: -0.18, longitude: -78.46 })
    expect(near.radiusMeters).toBe(100000)
    expect(parseSearchParams(new URLSearchParams('lat=-0.18&lng=-78.46&radius=0')).radiusMeters).toBe(1)
    expect(parseSearchParams(new URLSearchParams('lat=-0.18&lng=-78.46&radius=abc')).radiusMeters).toBe(DEFAULT_RADIUS_METERS)
  })

  it('never keeps a centre more precise than public coordinates', () => {
    expect(toSearchParams({ ...EMPTY_CRITERIA, center: { latitude: -0.1806789, longitude: -78.4678912 } }).toString())
      .toBe('lat=-0.181&lng=-78.468')
    expect(parseSearchParams(new URLSearchParams('lat=-0.1806789&lng=-78.4678912')).center)
      .toEqual({ latitude: -0.181, longitude: -78.468 })
  })

  it('discards DISTANCE sorting without a centre and negative or invalid pages', () => {
    expect(parseSearchParams(new URLSearchParams('sort=DISTANCE')).sort).toBeNull()
    expect(parseSearchParams(new URLSearchParams('sort=DISTANCE&lat=0&lng=0')).sort).toBe('DISTANCE')
    expect(parseSearchParams(new URLSearchParams('sort=RANDOM')).sort).toBeNull()
    expect(parseSearchParams(new URLSearchParams('page=-3')).page).toBe(0)
    expect(parseSearchParams(new URLSearchParams('page=x')).page).toBe(0)
  })

  it('limits colours to five unique values', () => {
    expect(parseColorInput(' negro, Blanco ,negro,, gris,café,crema,atigrado')).toEqual(['negro', 'Blanco', 'gris', 'café', 'crema'])
  })
})

describe('search criteria serialization', () => {
  it('round-trips the page URL and omits defaults', () => {
    const criteria: SearchCriteria = {
      ...EMPTY_CRITERIA,
      q: 'perro',
      types: ['LOST'],
      colors: ['negro', 'blanco'],
      center: QUITO,
      radiusMeters: 10000,
      sort: 'DISTANCE',
      page: 1,
    }
    const params = toSearchParams(criteria)
    expect(params.getAll('color')).toEqual(['negro', 'blanco'])
    expect(params.get('radius')).toBe('10000')
    expect(parseSearchParams(params)).toEqual({ ...criteria, center: { latitude: -0.181, longitude: -78.468 } })
    expect(toSearchParams(EMPTY_CRITERIA).toString()).toBe('')
  })

  it('maps criteria to the Search API contract with repeated keys', () => {
    const query = toApiQuery({
      ...EMPTY_CRITERIA,
      q: 'gato',
      types: ['LOST', 'SIGHTED'],
      species: ['CAT'],
      sexes: ['MALE'],
      breed: 'Siamés',
      colors: ['gris'],
      locality: 'Cumbayá',
      animalSize: 'Pequeño',
      ageRange: 'Cachorro',
      center: QUITO,
      radiusMeters: 2000,
      page: 3,
    })
    expect(query.get('q')).toBe('gato')
    expect(query.getAll('type')).toEqual(['LOST', 'SIGHTED'])
    expect(query.getAll('species')).toEqual(['CAT'])
    expect(query.getAll('sex')).toEqual(['MALE'])
    expect(query.get('breed')).toBe('Siamés')
    expect(query.getAll('color')).toEqual(['gris'])
    expect(query.get('locality')).toBe('Cumbayá')
    expect(query.get('animalSize')).toBe('Pequeño')
    expect(query.get('ageRange')).toBe('Cachorro')
    expect(query.get('nearLatitude')).toBe('-0.181')
    expect(query.get('nearLongitude')).toBe('-78.468')
    expect(query.get('radiusMeters')).toBe('2000')
    expect(query.get('sort')).toBe('RELEVANCE')
    expect(query.get('page')).toBe('3')
    expect(query.get('size')).toBe('20')
  })

  it('sends no location parameters without a centre and keeps the size within 1 to 50', () => {
    const query = toApiQuery(EMPTY_CRITERIA, 500)
    expect(query.has('nearLatitude')).toBe(false)
    expect(query.has('radiusMeters')).toBe(false)
    expect(query.get('size')).toBe('50')
    expect(query.get('sort')).toBe('NEWEST')
  })
})

describe('sorting rules', () => {
  it('offers DISTANCE only when a centre is set', () => {
    expect(availableSorts(EMPTY_CRITERIA)).toEqual(['RELEVANCE', 'NEWEST', 'OLDEST', 'EXPIRING_SOON'])
    expect(availableSorts({ ...EMPTY_CRITERIA, center: QUITO })).toContain('DISTANCE')
  })

  it('defaults to RELEVANCE with text and NEWEST without it', () => {
    expect(effectiveSort(EMPTY_CRITERIA)).toBe('NEWEST')
    expect(effectiveSort({ ...EMPTY_CRITERIA, q: 'perro' })).toBe('RELEVANCE')
    expect(effectiveSort({ ...EMPTY_CRITERIA, sort: 'DISTANCE' })).toBe('NEWEST')
    expect(effectiveSort({ ...EMPTY_CRITERIA, sort: 'OLDEST' })).toBe('OLDEST')
  })
})

describe('presentation helpers', () => {
  it('detects active filters', () => {
    expect(hasActiveFilters(EMPTY_CRITERIA)).toBe(false)
    expect(hasActiveFilters({ ...EMPTY_CRITERIA, center: QUITO })).toBe(true)
    expect(hasActiveFilters({ ...EMPTY_CRITERIA, colors: ['negro'] })).toBe(true)
  })

  it('formats radius and rounded distances in Spanish', () => {
    expect(formatRadius(500)).toBe('500 m')
    expect(formatRadius(5000)).toBe('5 km')
    expect(formatDistance(3)).toBe('a 10 m')
    expect(formatDistance(842)).toBe('a 840 m')
    expect(formatDistance(2345)).toMatch(/^a 2[.,]3 km$/)
  })

  it('maps only results with public coordinates', () => {
    const base = { id: 'a', latitude: -0.18, longitude: -78.47 } as SearchReportItem
    expect(mappableResults([base, { ...base, id: 'b', latitude: null, longitude: null }]).map((item) => item.id)).toEqual(['a'])
  })
})
