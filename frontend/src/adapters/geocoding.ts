import { apiUrl } from '../apiBase'
export interface AddressSuggestion {
  label: string
  latitude: number
  longitude: number
  type?: string | null
}

export const GEOCODING_UNAVAILABLE_MESSAGE =
  'No pudimos consultar las direcciones. Puedes escribir la dirección manualmente.'

export class GeocodingError extends Error {
  constructor(message = GEOCODING_UNAVAILABLE_MESSAGE) {
    super(message)
    this.name = 'GeocodingError'
  }
}

function isAbortError(cause: unknown): boolean {
  return cause instanceof DOMException && cause.name === 'AbortError'
}

function isSuggestion(value: unknown): value is AddressSuggestion {
  if (!value || typeof value !== 'object') return false
  const candidate = value as Record<string, unknown>
  return typeof candidate.label === 'string'
    && typeof candidate.latitude === 'number'
    && Number.isFinite(candidate.latitude)
    && typeof candidate.longitude === 'number'
    && Number.isFinite(candidate.longitude)
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    throw new GeocodingError()
  }
}

export async function searchAddresses(
  query: string,
  signal?: AbortSignal,
  limit = 5,
): Promise<AddressSuggestion[]> {
  const params = new URLSearchParams({ q: query.trim(), limit: String(limit) })
  let response: Response
  try {
    response = await fetch(apiUrl(`/api/geocoding/search?${params.toString()}`), {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
  } catch (cause) {
    if (isAbortError(cause)) throw cause
    throw new GeocodingError()
  }
  if (!response.ok) {
    throw new GeocodingError()
  }
  const body = await readJson(response)
  if (!Array.isArray(body)) {
    throw new GeocodingError()
  }
  return body.filter(isSuggestion)
}

export async function reverseGeocode(
  latitude: number,
  longitude: number,
  signal?: AbortSignal,
): Promise<AddressSuggestion | null> {
  const params = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
  })
  let response: Response
  try {
    response = await fetch(apiUrl(`/api/geocoding/reverse?${params.toString()}`), {
      signal,
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    })
  } catch (cause) {
    if (isAbortError(cause)) throw cause
    throw new GeocodingError()
  }
  if (response.status === 404) return null
  if (!response.ok) {
    throw new GeocodingError()
  }
  const body = await readJson(response)
  if (!isSuggestion(body)) {
    throw new GeocodingError()
  }
  return body
}
