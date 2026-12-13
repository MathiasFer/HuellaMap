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
  validateReportForm,
  type ReportFormValues,
} from './reportFormState'

const VALID_FORM: ReportFormValues = {
  species: 'DOG',
  size: 'Mediano',
  ageRange: 'Adulto',
  colors: 'café, blanco',
  description: 'Perro con collar rojo.',
}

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

describe('report form validation', () => {
  it('accepts complete Spanish report fields', () => {
    expect(validateReportForm(VALID_FORM)).toBe('')
  })

  it('requires a manually selected species', () => {
    expect(validateReportForm({ ...VALID_FORM, species: 'UNKNOWN' })).toContain('Selecciónala manualmente')
  })

  it('requires size, age, at least one color and a description', () => {
    expect(validateReportForm({ ...VALID_FORM, size: '   ' })).toBe('Ingresa el tamaño de la mascota.')
    expect(validateReportForm({ ...VALID_FORM, ageRange: '' })).toBe('Ingresa la edad aproximada.')
    expect(validateReportForm({ ...VALID_FORM, colors: ' , ' })).toBe('Ingresa al menos un color.')
    expect(validateReportForm({ ...VALID_FORM, description: ' ' })).toBe('Ingresa una descripción.')
  })

  it('enforces backend color count and length limits with Spanish messages', () => {
    expect(validateReportForm({ ...VALID_FORM, colors: 'uno, dos, tres, cuatro, cinco, seis' }))
      .toBe('Ingresa como máximo 5 colores.')
    expect(validateReportForm({ ...VALID_FORM, colors: 'a'.repeat(33) }))
      .toBe('Cada color debe tener 32 caracteres o menos.')
  })
})
