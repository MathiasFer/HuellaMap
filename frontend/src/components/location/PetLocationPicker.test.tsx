// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  GeocodingError,
  type AddressSuggestion,
} from '../../adapters/geocoding'
import { GeolocationError } from '../../adapters/geolocation'
import * as geocoding from '../../adapters/geocoding'
import * as geolocation from '../../adapters/geolocation'
import PetLocationPicker from './PetLocationPicker'
import { EMPTY_LOCATION, type PetLocationValue } from './locationState'

vi.mock('../../adapters/geocoding', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../adapters/geocoding')>()
  return { ...actual, searchAddresses: vi.fn(), reverseGeocode: vi.fn() }
})

vi.mock('../../adapters/geolocation', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../adapters/geolocation')>()
  return { ...actual, getCurrentCoordinates: vi.fn() }
})

vi.mock('./LocationMap', () => ({
  default: ({ onSelect }: { onSelect: (latitude: number, longitude: number) => void }) => (
    <button type="button" onClick={() => onSelect(-0.2, -78.5)}>
      Seleccionar marcador de prueba
    </button>
  ),
}))

const searchAddresses = vi.mocked(geocoding.searchAddresses)
const reverseGeocode = vi.mocked(geocoding.reverseGeocode)
const getCurrentCoordinates = vi.mocked(geolocation.getCurrentCoordinates)

function Harness({ initial = { ...EMPTY_LOCATION } }: { initial?: PetLocationValue }) {
  const [value, setValue] = useState(initial)
  return (
    <>
      <PetLocationPicker value={value} onChange={setValue} />
      <pre data-testid="location-value">{JSON.stringify(value)}</pre>
    </>
  )
}

function currentValue(): PetLocationValue {
  return JSON.parse(screen.getByTestId('location-value').textContent ?? '{}') as PetLocationValue
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((next) => {
    resolve = next
  })
  return { promise, resolve }
}

beforeEach(() => {
  searchAddresses.mockReset().mockResolvedValue([])
  reverseGeocode.mockReset().mockResolvedValue(null)
  getCurrentCoordinates.mockReset()
})

afterEach(() => {
  cleanup()
})

describe('unified pet location picker', () => {
  it('does not request geolocation on initial render', () => {
    render(<Harness />)

    expect(getCurrentCoordinates).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Ubicación de la mascota')).toBeTruthy()
  })

  it('keeps manual entry usable and clears stale coordinates', () => {
    render(<Harness initial={{
      address: 'Quito',
      latitude: -0.18,
      longitude: -78.48,
      accuracyMeters: 100,
    }} />)

    fireEvent.change(screen.getByLabelText('Ubicación de la mascota'), {
      target: { value: 'La' },
    })

    expect(currentValue()).toEqual({
      address: 'La',
      latitude: null,
      longitude: null,
      accuracyMeters: null,
    })
  })

  it('searches and applies a selected address suggestion', async () => {
    searchAddresses.mockResolvedValue([{
      label: 'La Floresta, Quito',
      latitude: -0.196,
      longitude: -78.487,
      type: 'district',
    }])
    render(<Harness />)

    fireEvent.change(screen.getByLabelText('Ubicación de la mascota'), {
      target: { value: 'La Floresta' },
    })
    fireEvent.click(await screen.findByRole('option', { name: 'La Floresta, Quito' }))

    expect(currentValue()).toEqual({
      address: 'La Floresta, Quito',
      latitude: -0.196,
      longitude: -78.487,
      accuracyMeters: 100,
    })
    expect(screen.getByText(/Ubicación seleccionada/)).toBeTruthy()
  })

  it('reverse geocodes a successful mocked browser position', async () => {
    getCurrentCoordinates.mockResolvedValue({ latitude: -0.18, longitude: -78.48, accuracy: 22 })
    reverseGeocode.mockResolvedValue({
      label: 'Av. Amazonas, Quito',
      latitude: -0.18,
      longitude: -78.48,
      type: 'street',
    })
    render(<Harness />)

    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación actual' }))

    await waitFor(() => expect(currentValue().address).toBe('Av. Amazonas, Quito'))
    expect(currentValue()).toEqual({
      address: 'Av. Amazonas, Quito',
      latitude: -0.18,
      longitude: -78.48,
      accuracyMeters: 22,
    })
  })

  it('shows distinct Spanish messages for permission denial and timeout', async () => {
    getCurrentCoordinates.mockRejectedValueOnce(new GeolocationError(
      'permission-denied',
      'No diste permiso para usar tu ubicación. Puedes escribir la dirección manualmente.',
    ))
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación actual' }))
    expect((await screen.findByRole('alert')).textContent).toContain('No diste permiso')

    cleanup()
    getCurrentCoordinates.mockRejectedValueOnce(new GeolocationError(
      'timeout',
      'La búsqueda de tu ubicación tardó demasiado. Reintenta o escribe la dirección manualmente.',
    ))
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación actual' }))
    expect((await screen.findByRole('alert')).textContent).toContain('tardó demasiado')
  })

  it('keeps coordinates when reverse geocoding fails and allows manual fallback', async () => {
    getCurrentCoordinates.mockResolvedValue({ latitude: -0.18, longitude: -78.48, accuracy: 25 })
    reverseGeocode.mockRejectedValue(new GeocodingError())
    render(<Harness />)

    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación actual' }))
    expect(await screen.findByText(/No pudimos obtener la dirección/)).toBeTruthy()
    expect(currentValue()).toMatchObject({
      address: '',
      latitude: -0.18,
      longitude: -78.48,
      accuracyMeters: 25,
    })

    fireEvent.change(screen.getByLabelText('Ubicación de la mascota'), {
      target: { value: 'La Floresta' },
    })
    expect(currentValue()).toMatchObject({
      address: 'La Floresta',
      latitude: null,
      longitude: null,
    })
  })

  it('applies a map marker selection and synchronizes the address', async () => {
    reverseGeocode.mockResolvedValue({
      label: 'Centro, Quito',
      latitude: -0.2,
      longitude: -78.5,
      type: 'district',
    })
    render(<Harness />)

    fireEvent.click(screen.getByRole('button', { name: 'Seleccionar marcador de prueba' }))

    await waitFor(() => expect(currentValue().address).toBe('Centro, Quito'))
    expect(currentValue()).toEqual({
      address: 'Centro, Quito',
      latitude: -0.2,
      longitude: -78.5,
      accuracyMeters: 100,
    })
  })

  it('ignores an outdated autocomplete response', async () => {
    const first = deferred<AddressSuggestion[]>()
    const second = deferred<AddressSuggestion[]>()
    searchAddresses.mockImplementation((query) => (
      query === 'Quito' ? first.promise : second.promise
    ))
    render(<Harness />)
    const input = screen.getByLabelText('Ubicación de la mascota')

    fireEvent.change(input, { target: { value: 'Quito' } })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)) })
    fireEvent.change(input, { target: { value: 'Quito Norte' } })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)) })

    first.resolve([{ label: 'Resultado viejo', latitude: 1, longitude: 1 }])
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(screen.queryByText('Resultado viejo')).toBeNull()

    second.resolve([{ label: 'Resultado nuevo', latitude: 2, longitude: 2 }])
    expect(await screen.findByText('Resultado nuevo')).toBeTruthy()
  })

  it('prevents an outdated reverse geocode from overwriting a manual address', async () => {
    const reverse = deferred<AddressSuggestion | null>()
    getCurrentCoordinates.mockResolvedValue({ latitude: -0.18, longitude: -78.48, accuracy: 20 })
    reverseGeocode.mockReturnValue(reverse.promise)
    render(<Harness />)
    const input = screen.getByLabelText('Ubicación de la mascota')

    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación actual' }))
    await waitFor(() => expect(currentValue().latitude).toBe(-0.18))
    fireEvent.change(input, { target: { value: 'Dirección manual' } })

    reverse.resolve({ label: 'Dirección automática', latitude: -0.18, longitude: -78.48 })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })

    expect((input as HTMLInputElement).value).toBe('Dirección manual')
    expect(currentValue()).toMatchObject({
      address: 'Dirección manual',
      latitude: null,
      longitude: null,
    })
  })
})
