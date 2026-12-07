export interface Coordinates {
  latitude: number
  longitude: number
  accuracy: number
}

export type GeolocationErrorReason =
  | 'unsupported'
  | 'permission-denied'
  | 'unavailable'
  | 'timeout'
  | 'unknown'

export class GeolocationError extends Error {
  readonly reason: GeolocationErrorReason

  constructor(reason: GeolocationErrorReason, message: string) {
    super(message)
    this.name = 'GeolocationError'
    this.reason = reason
  }
}

export interface GeolocationOptions {
  timeoutMs?: number
  maximumAgeMs?: number
  highAccuracy?: boolean
}

const DEFAULT_TIMEOUT_MS = 10_000
const DEFAULT_MAXIMUM_AGE_MS = 60_000

function reasonFor(code: number): GeolocationErrorReason {
  if (code === 1) return 'permission-denied'
  if (code === 2) return 'unavailable'
  if (code === 3) return 'timeout'
  return 'unknown'
}

function messageFor(reason: GeolocationErrorReason): string {
  if (reason === 'permission-denied') {
    return 'No diste permiso para usar tu ubicación. Puedes escribir la dirección manualmente.'
  }
  if (reason === 'unavailable') {
    return 'Tu ubicación no está disponible en este momento. Reintenta o escribe la dirección manualmente.'
  }
  if (reason === 'timeout') {
    return 'La búsqueda de tu ubicación tardó demasiado. Reintenta o escribe la dirección manualmente.'
  }
  if (reason === 'unsupported') {
    return 'Este navegador no ofrece geolocalización. Puedes escribir la dirección manualmente.'
  }
  return 'No se pudo obtener tu ubicación. Reintenta o escribe la dirección manualmente.'
}

export function geolocationErrorMessage(cause: unknown): string {
  if (cause instanceof GeolocationError) return cause.message
  if (cause instanceof Error && cause.message) return cause.message
  return messageFor('unknown')
}

export function getCurrentCoordinates(options: GeolocationOptions = {}): Promise<Coordinates> {
  if (typeof navigator === 'undefined' || !navigator.geolocation) {
    return Promise.reject(new GeolocationError('unsupported', messageFor('unsupported')))
  }
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(
      ({ coords }) =>
        resolve({
          latitude: coords.latitude,
          longitude: coords.longitude,
          accuracy: coords.accuracy,
        }),
      (error) => {
        const reason = reasonFor(error.code)
        reject(new GeolocationError(reason, messageFor(reason)))
      },
      {
        enableHighAccuracy: options.highAccuracy ?? true,
        timeout: options.timeoutMs ?? DEFAULT_TIMEOUT_MS,
        maximumAge: options.maximumAgeMs ?? DEFAULT_MAXIMUM_AGE_MS,
      },
    )
  })
}
