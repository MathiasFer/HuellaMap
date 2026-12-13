import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  GeolocationError,
  getCurrentCoordinates,
  geolocationErrorMessage,
} from './geolocation'

function stubGeolocation(getCurrentPosition: ReturnType<typeof vi.fn>) {
  vi.stubGlobal('navigator', { geolocation: { getCurrentPosition } })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('browser geolocation adapter', () => {
  it('resolves latitude, longitude, and accuracy from the browser', async () => {
    const getCurrentPosition = vi.fn((success: PositionCallback) => {
      success({
        coords: { latitude: -0.1807, longitude: -78.4678, accuracy: 24 },
      } as GeolocationPosition)
    })
    stubGeolocation(getCurrentPosition)

    await expect(getCurrentCoordinates()).resolves.toEqual({
      latitude: -0.1807,
      longitude: -78.4678,
      accuracy: 24,
    })
  })

  it('distinguishes permission denial, unavailable location, and timeout', async () => {
    const cases = [
      { code: 1, reason: 'permission-denied', text: 'No diste permiso' },
      { code: 2, reason: 'unavailable', text: 'no está disponible' },
      { code: 3, reason: 'timeout', text: 'tardó demasiado' },
    ] as const

    for (const testCase of cases) {
      const getCurrentPosition = vi.fn((_success: PositionCallback, error: PositionErrorCallback) => {
        error({ code: testCase.code, message: 'browser detail' } as GeolocationPositionError)
      })
      stubGeolocation(getCurrentPosition)

      const failure = await getCurrentCoordinates().catch((cause: unknown) => cause)

      expect(failure).toBeInstanceOf(GeolocationError)
      expect((failure as GeolocationError).reason).toBe(testCase.reason)
      expect(geolocationErrorMessage(failure)).toContain(testCase.text)
    }
  })

  it('reports unsupported browsers without throwing a browser exception', async () => {
    vi.stubGlobal('navigator', {})

    const failure = await getCurrentCoordinates().catch((cause: unknown) => cause)

    expect(failure).toBeInstanceOf(GeolocationError)
    expect((failure as GeolocationError).reason).toBe('unsupported')
    expect(geolocationErrorMessage(failure)).toContain('no ofrece geolocalización')
  })

  it('never exposes an unexpected browser exception message', () => {
    expect(geolocationErrorMessage(new Error('User denied Geolocation'))).toBe(
      'No se pudo obtener tu ubicación. Reintenta o escribe la dirección manualmente.',
    )
  })
})
