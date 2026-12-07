import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  GEOCODING_UNAVAILABLE_MESSAGE,
  GeocodingError,
  reverseGeocode,
  searchAddresses,
} from './geocoding'

const fetchMock = vi.fn<typeof fetch>()

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Reports Service geocoding adapter', () => {
  it('requests debounced address suggestions from the backend proxy', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify([
      { label: 'La Floresta, Quito', latitude: -0.196, longitude: -78.487, type: 'district' },
      { label: 'Invalid', latitude: 'not-a-number', longitude: 1 },
    ]), { status: 200 }))

    const suggestions = await searchAddresses('La Floresta', undefined, 4)

    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toContain('/api/geocoding/search?')
    expect(String(url)).toContain('q=La+Floresta')
    expect(String(url)).toContain('limit=4')
    expect(init?.cache).toBe('no-store')
    expect(suggestions).toEqual([
      { label: 'La Floresta, Quito', latitude: -0.196, longitude: -78.487, type: 'district' },
    ])
  })

  it('surfaces a Spanish fallback when the provider cannot be reached', async () => {
    fetchMock.mockResolvedValue(new Response('unavailable', { status: 503 }))

    const failure = await searchAddresses('Quito').catch((cause: unknown) => cause)

    expect(failure).toBeInstanceOf(GeocodingError)
    expect((failure as Error).message).toBe(GEOCODING_UNAVAILABLE_MESSAGE)
  })

  it('reverse geocodes a coordinate and treats 404 as no address', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      label: 'Av. Amazonas, Quito',
      latitude: -0.18,
      longitude: -78.48,
      type: 'street',
    }), { status: 200 }))

    await expect(reverseGeocode(-0.18, -78.48)).resolves.toMatchObject({
      label: 'Av. Amazonas, Quito',
    })

    fetchMock.mockResolvedValueOnce(new Response(null, { status: 404 }))
    await expect(reverseGeocode(0, 0)).resolves.toBeNull()
  })

  it('wraps network failures but preserves aborts', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await expect(searchAddresses('Quito')).rejects.toBeInstanceOf(GeocodingError)

    const abort = new DOMException('Aborted', 'AbortError')
    fetchMock.mockRejectedValueOnce(abort)
    await expect(searchAddresses('Quito')).rejects.toBe(abort)
  })
})
