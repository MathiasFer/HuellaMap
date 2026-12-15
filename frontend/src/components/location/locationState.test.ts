import { describe, expect, it } from 'vitest'
import { buildLocationFields } from '../reports/reportFormState'
import {
  applyReverseAddress,
  applySuggestion,
  EMPTY_LOCATION,
  fitAddress,
  MAX_ADDRESS_LENGTH,
} from './locationState'

// A real geocoding label of 112 characters. Reports answered 400 to it.
const LONG_LABEL =
  'Centro de exposiciones Quito [La Carolina], Avenida Río Amazonas, 170507 Quito, La Carolina, Pichincha, Ecuador'
const FITTED = 'Centro de exposiciones Quito [La Carolina], Avenida Río Amazonas, 170507 Quito, La Carolina'
const POINT = { latitude: -0.18, longitude: -78.48 }

describe('address length', () => {
  it('drops whole trailing parts of a long label', () => {
    expect(LONG_LABEL.length).toBeGreaterThan(MAX_ADDRESS_LENGTH)
    expect(fitAddress(LONG_LABEL)).toBe(FITTED)
  })

  it('keeps a label at the limit and cuts one without commas', () => {
    expect(fitAddress('a'.repeat(MAX_ADDRESS_LENGTH))).toHaveLength(MAX_ADDRESS_LENGTH)
    expect(fitAddress('a'.repeat(MAX_ADDRESS_LENGTH + 1))).toHaveLength(MAX_ADDRESS_LENGTH)
  })

  it('sends a valid locality with the coordinates of a suggestion', () => {
    const location = applySuggestion(EMPTY_LOCATION, { ...POINT, label: LONG_LABEL, type: 'place' })
    expect(buildLocationFields(location, { editing: false, hadCoordinatesInitially: false }))
      .toMatchObject({ ...POINT, locality: FITTED })
  })

  it('fits the address of a map point and keeps its coordinates', () => {
    expect(applyReverseAddress({ ...EMPTY_LOCATION, ...POINT }, LONG_LABEL))
      .toMatchObject({ ...POINT, address: FITTED })
  })
})
