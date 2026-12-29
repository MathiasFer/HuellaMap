import { describe, expect, it } from 'vitest'
import {
  DEFAULT_POSITION,
  densityColor,
  DENSITY_STEPS,
  hasInvalidPeriod,
  parseMapCriteria,
  parseMapPosition,
  toMapQuery,
  withCriteria,
  withPosition,
} from './mapCriteria'

const params = (value: string) => new URLSearchParams(value)

describe('map criteria', () => {
  it('drops values the Map service would reject', () => {
    expect(parseMapCriteria(params('type=LOST&type=X&species=CAT&from=2026-02-30&to=2026-12-31&view=other&source=IMPORTED'))).toEqual({
      types: ['LOST'], species: ['CAT'], publishedFrom: '', publishedTo: '2026-12-31', view: 'markers',
    })
    expect(parseMapPosition(params('lat=-0.18071&lng=-78.46783&zoom=14'))).toEqual({ latitude: -0.181, longitude: -78.468, zoom: 14 })
    expect(parseMapPosition(params('lat=999&lng=1'))).toEqual(DEFAULT_POSITION)
    expect(parseMapPosition(params('lat=1&lng=1&zoom=40')).zoom).toBe(DEFAULT_POSITION.zoom)
  })

  it('keeps the position when filters change and the filters when the map moves', () => {
    const moved = withPosition(params('type=LOST&view=heat'), { latitude: -0.20049, longitude: -78.5, zoom: 13 })
    expect(moved.toString()).toBe('type=LOST&view=heat&lat=-0.2&lng=-78.5&zoom=13')
    const filtered = withCriteria(moved, { ...parseMapCriteria(moved), types: [], species: ['DOG'] })
    expect(filtered.toString()).toBe('species=DOG&view=heat&lat=-0.2&lng=-78.5&zoom=13')
  })

  it('covers the whole viewport within the limits of the service', () => {
    const criteria = parseMapCriteria(params('type=LOST&from=2026-12-01&to=2026-12-31'))
    const query = toMapQuery(criteria, { bounds: { west: -200, south: -0.21119, east: -78.41111, north: 89 }, zoom: 12 })
    expect(query.toString()).toBe('west=-180&south=-0.2112&east=-78.4111&north=85&zoom=12&type=LOST&publishedFrom=2026-12-01&publishedTo=2026-12-31')
  })

  it('detects an inverted period and colours by fixed limits', () => {
    expect(hasInvalidPeriod(parseMapCriteria(params('from=2026-12-02&to=2026-12-01')))).toBe(true)
    expect(hasInvalidPeriod(parseMapCriteria(params('from=2026-12-02')))).toBe(false)
    expect([5, 9, 10, 24, 25, 99, 100, 5000].map(densityColor)).toEqual(
      [0, 0, 1, 1, 2, 2, 3, 3].map((step) => DENSITY_STEPS[step]!.color))
  })
})
