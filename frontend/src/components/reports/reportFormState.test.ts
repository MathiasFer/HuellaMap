import { describe, expect, it } from 'vitest'
import type { ReportPayload } from '../../api'
import {
  EMPTY_LOCATION,
  locationFromReport,
  MANUAL_LOCATION_ACCURACY_METERS,
} from '../location/locationState'
import {
  buildCreateReportPayload,
  buildLocationFields,
} from './reportFormState'

describe('report location payload', () => {
  it('keeps a manual address without inventing coordinates', () => {
    const fields = buildLocationFields(
      { ...EMPTY_LOCATION, address: 'La Floresta, Quito' },
      { editing: false, hadCoordinatesInitially: false },
    )

    expect(fields).toEqual({ locality: 'La Floresta, Quito' })
  })

  it('sends coordinates and a manual accuracy for a confirmed suggestion or marker', () => {
    const fields = buildLocationFields(
      {
        address: 'La Floresta, Quito',
        latitude: -0.196,
        longitude: -78.487,
        accuracyMeters: null,
      },
      { editing: false, hadCoordinatesInitially: false },
    )

    expect(fields).toEqual({
      locality: 'La Floresta, Quito',
      latitude: -0.196,
      longitude: -78.487,
      locationAccuracyMeters: MANUAL_LOCATION_ACCURACY_METERS,
    })
  })

  it('requests coordinate removal when editing an address without a new point', () => {
    const fields = buildLocationFields(
      { ...EMPTY_LOCATION, address: 'Centro histórico' },
      { editing: true, hadCoordinatesInitially: true },
    )

    expect(fields).toEqual({
      locality: 'Centro histórico',
      clearCoordinates: true,
    })
  })

  it('does not send a client-side expiration date so the backend default applies', () => {
    const payload: ReportPayload = {
      type: 'LOST',
      species: 'DOG',
      sex: 'UNKNOWN',
      size: 'Mediano',
      ageRange: 'Adulto',
      colors: ['café'],
      description: 'Perro con collar.',
      ...buildLocationFields(EMPTY_LOCATION, { editing: false, hadCoordinatesInitially: false }),
    }

    const result = buildCreateReportPayload(payload, 'LOST', null, false)

    expect(result).not.toHaveProperty('validUntil')
    expect(result.publishImage).toBe(false)
  })

  it('restores stored coordinates and accuracy when editing a report', () => {
    expect(locationFromReport({
      locality: 'Quito',
      latitude: -0.18,
      longitude: -78.48,
      locationAccuracyMeters: 35,
    })).toEqual({
      address: 'Quito',
      latitude: -0.18,
      longitude: -78.48,
      accuracyMeters: 35,
    })
  })
})
