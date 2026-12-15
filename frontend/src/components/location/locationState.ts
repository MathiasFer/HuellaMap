import type { AddressSuggestion } from '../../adapters/geocoding'
import type { Coordinates } from '../../adapters/geolocation'

export const MANUAL_LOCATION_ACCURACY_METERS = 100
/** Reports rejects a longer locality. */
export const MAX_ADDRESS_LENGTH = 100

export interface PetLocationValue {
  address: string
  latitude: number | null
  longitude: number | null
  accuracyMeters: number | null
}

export const EMPTY_LOCATION: PetLocationValue = {
  address: '',
  latitude: null,
  longitude: null,
  accuracyMeters: null,
}

export interface ReportLocationSource {
  locality?: string | null
  latitude?: number | null
  longitude?: number | null
  locationAccuracyMeters?: number | null
}

export function locationFromReport(report: ReportLocationSource | null): PetLocationValue {
  if (!report) return { ...EMPTY_LOCATION }
  const hasPoint = report.latitude != null && report.longitude != null
  return {
    address: report.locality ?? '',
    latitude: hasPoint ? report.latitude ?? null : null,
    longitude: hasPoint ? report.longitude ?? null : null,
    accuracyMeters: hasPoint
      ? report.locationAccuracyMeters ?? MANUAL_LOCATION_ACCURACY_METERS
      : null,
  }
}

export function hasCoordinates(
  value: Pick<PetLocationValue, 'latitude' | 'longitude'>,
): value is Pick<PetLocationValue, 'latitude' | 'longitude'> & { latitude: number; longitude: number } {
  return value.latitude != null && value.longitude != null
}

export function applyAddressText(value: PetLocationValue, address: string): PetLocationValue {
  return {
    ...value,
    address,
    latitude: null,
    longitude: null,
    accuracyMeters: null,
  }
}

/** Geocoding labels can exceed the limit: drops whole trailing parts (country, province) until they fit. */
export function fitAddress(label: string): string {
  let address = label.trim()
  while (address.length > MAX_ADDRESS_LENGTH && address.includes(',')) {
    address = address.slice(0, address.lastIndexOf(',')).trim()
  }
  return address.slice(0, MAX_ADDRESS_LENGTH).trim()
}

export function applySuggestion(
  _value: PetLocationValue,
  suggestion: AddressSuggestion,
): PetLocationValue {
  return {
    address: fitAddress(suggestion.label),
    latitude: suggestion.latitude,
    longitude: suggestion.longitude,
    accuracyMeters: MANUAL_LOCATION_ACCURACY_METERS,
  }
}

export function applyGeolocation(
  _value: PetLocationValue,
  coordinates: Coordinates,
): PetLocationValue {
  return {
    address: '',
    latitude: coordinates.latitude,
    longitude: coordinates.longitude,
    accuracyMeters: coordinates.accuracy,
  }
}

export function applyMapCoordinates(
  _value: PetLocationValue,
  latitude: number,
  longitude: number,
): PetLocationValue {
  return {
    address: '',
    latitude,
    longitude,
    accuracyMeters: MANUAL_LOCATION_ACCURACY_METERS,
  }
}

export function applyReverseAddress(
  value: PetLocationValue,
  label: string | null,
): PetLocationValue {
  return {
    ...value,
    address: fitAddress(label ?? ''),
  }
}

export function coordinateLabel(value: Pick<PetLocationValue, 'latitude' | 'longitude'>): string {
  if (value.latitude == null || value.longitude == null) return ''
  return `${value.latitude.toFixed(5)}, ${value.longitude.toFixed(5)}`
}
