import type { ReportPayload, ReportType } from '../../api'
import {
  hasCoordinates,
  MANUAL_LOCATION_ACCURACY_METERS,
  type PetLocationValue,
} from '../location/locationState'

export const PHOTO_PUBLICATION_CONSENT_LABEL =
  'Autorizo que la fotografía sea visible públicamente en HuellaMap.'

export const LOCATION_PUBLICATION_NOTICE =
  'La ubicación del reporte se mostrará públicamente de forma aproximada para proteger tu privacidad.'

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
