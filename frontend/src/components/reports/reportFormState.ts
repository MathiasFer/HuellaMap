import type { ReportPayload, ReportType, Species } from '../../api'
import {
  hasCoordinates,
  MANUAL_LOCATION_ACCURACY_METERS,
  type PetLocationValue,
} from '../location/locationState'

export const PHOTO_PUBLICATION_CONSENT_LABEL =
  'Autorizo que la fotografía sea visible públicamente en HuellaMap.'

export const LOCATION_PUBLICATION_NOTICE =
  'La ubicación del reporte se mostrará públicamente de forma aproximada para proteger tu privacidad.'

export interface ReportFormValues {
  species: Species | 'UNKNOWN'
  size: string
  ageRange: string
  colors: string
  description: string
}

export function validateReportForm(values: ReportFormValues): string {
  if (values.species === 'UNKNOWN') {
    return 'El análisis no pudo identificar la especie. Selecciónala manualmente para continuar.'
  }
  if (!values.size.trim()) return 'Ingresa el tamaño de la mascota.'
  if (values.size.trim().length > 80) return 'El tamaño no puede superar los 80 caracteres.'
  if (!values.ageRange.trim()) return 'Ingresa la edad aproximada.'
  if (values.ageRange.trim().length > 80) return 'La edad aproximada no puede superar los 80 caracteres.'
  const colors = values.colors.split(',').map((color) => color.trim()).filter(Boolean)
  if (colors.length === 0) return 'Ingresa al menos un color.'
  if (colors.length > 5) return 'Ingresa como máximo 5 colores.'
  if (colors.some((color) => color.length > 32)) return 'Cada color debe tener 32 caracteres o menos.'
  if (!values.description.trim()) return 'Ingresa una descripción.'
  if (values.description.trim().length > 2000) return 'La descripción no puede superar los 2000 caracteres.'
  return ''
}

export interface LocationPayloadFields {
  locality: string | null
  latitude?: number
  longitude?: number
  locationAccuracyMeters?: number
  clearCoordinates?: boolean
}

export function buildLocationFields(
  location: PetLocationValue,
  options: { editing: boolean; hadCoordinatesInitially: boolean },
): LocationPayloadFields {
  const locality = location.address.trim() || null
  if (hasCoordinates(location)) {
    return {
      locality,
      latitude: location.latitude,
      longitude: location.longitude,
      locationAccuracyMeters: location.accuracyMeters ?? MANUAL_LOCATION_ACCURACY_METERS,
    }
  }
  if (options.editing && options.hadCoordinatesInitially) {
    return { locality, clearCoordinates: true }
  }
  return { locality }
}

export function buildCreateReportPayload(
  payload: ReportPayload,
  type: ReportType,
  file: File | null,
  publishImage: boolean,
): ReportPayload {
  return {
    ...payload,
    type,
    publishImage: Boolean(file && publishImage),
  }
}
