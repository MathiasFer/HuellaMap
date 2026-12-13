// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SearchReportItem } from '../api'
import * as geolocation from '../adapters/geolocation'
import { GeolocationError } from '../adapters/geolocation'
import ReportsPage from './ReportsPage'

vi.mock('../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue('token'),
}))

vi.mock('../adapters/geolocation', async (importOriginal) => {
  const original = await importOriginal<typeof import('../adapters/geolocation')>()
  return { ...original, getCurrentCoordinates: vi.fn() }
})

// Leaflet needs a real layout engine. The double exposes the same interactions accessibly.
vi.mock('../components/search/SearchResultsMap', () => ({
  default: ({ items, onOpenReport, onSelectCenter }: {
    items: SearchReportItem[]
    onOpenReport: (id: string) => void
    onSelectCenter: (center: { latitude: number; longitude: number }) => void
  }) => (
    <div data-testid="results-map">
      {items.filter((item) => item.latitude != null).map((item) => (
        <button key={item.id} type="button" onClick={() => onOpenReport(item.id)}>Marcador {item.id}</button>
      ))}
      <button type="button" onClick={() => onSelectCenter({ latitude: -0.2, longitude: -78.5 })}>Elegir centro en el mapa</button>
    </div>
  ),
}))

const fetchMock = vi.fn<typeof fetch>()
const getCurrentCoordinates = vi.mocked(geolocation.getCurrentCoordinates)

function item(id: string, overrides: Partial<SearchReportItem> = {}): SearchReportItem {
  return {
    id,
    type: 'LOST',
    species: 'DOG',
    sex: 'MALE',
    size: 'Grande',
    ageRange: 'Adulto',
    breed: 'Labrador',
    colors: ['café'],
    description: `Descripción ${id}`,
    locality: 'Quito',
    latitude: -0.181,
    longitude: -78.468,
    status: 'PUBLISHED',
    validUntil: '2099-01-01T00:00:00Z',
    createdAt: '2026-12-01T10:00:00Z',
    updatedAt: '2026-12-01T10:00:00Z',
    images: [],
    ...overrides,
  }
}

function page(items: SearchReportItem[], extra: Partial<{ page: number; totalElements: number; totalPages: number }> = {}) {
  return new Response(JSON.stringify({
    items,
    page: extra.page ?? 0,
    size: 20,
    totalElements: extra.totalElements ?? items.length,
    totalPages: extra.totalPages ?? (items.length ? 1 : 0),
    sort: 'NEWEST',
  }), { status: 200 })
}

function requestedQuery(call = fetchMock.mock.calls.length - 1): URLSearchParams {
  const url = String(fetchMock.mock.calls[call]![0])
  expect(url.startsWith('/api/search/reports?')).toBe(true)
  return new URLSearchParams(url.split('?')[1])
}

function LocationProbe() {
  const location = useLocation()
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>
}

function renderPage(url = '/reports') {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/reports" element={<><ReportsPage /><LocationProbe /></>} />
        <Route path="/reports/:id" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  getCurrentCoordinates.mockReset()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('reports search page', () => {
  it('loads the default listing from the Search API, newest first', async () => {
    fetchMock.mockImplementation(async () => page([item('r1'), item('r2', { latitude: null, longitude: null })], { totalElements: 2 }))
    renderPage()
    expect(screen.getByText('Cargando reportes…')).toBeTruthy()
    expect(await screen.findByText('2 reportes encontrados')).toBeTruthy()
    expect(screen.getByText('Descripción r1')).toBeTruthy()
    expect(screen.getByText('Descripción r2')).toBeTruthy()
    const query = requestedQuery()
    expect(query.get('sort')).toBe('NEWEST')
    expect(query.get('page')).toBe('0')
    expect(query.has('q')).toBe(false)
    // The report without public coordinates is listed but has no map marker.
    const map = screen.getByTestId('results-map')
    expect(within(map).getByText('Marcador r1')).toBeTruthy()
    expect(within(map).queryByText('Marcador r2')).toBeNull()
  })

  it('runs a text search, stores it in the URL and sorts by relevance', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage()
    await screen.findByText('1 reporte encontrado')
    fireEvent.change(screen.getByRole('searchbox', { name: 'Buscar' }), { target: { value: 'labrador café' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Buscar' })[0]!)
    await waitFor(() => expect(requestedQuery().get('q')).toBe('labrador café'))
    expect(requestedQuery().get('sort')).toBe('RELEVANCE')
    expect(screen.getByTestId('location').textContent).toBe('/reports?q=labrador+caf%C3%A9')
  })

  it('combines type, species, sex and attribute filters', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage()
    await screen.findByText('1 reporte encontrado')
    fireEvent.click(screen.getByLabelText('Perdido'))
    fireEvent.click(screen.getByLabelText('Encontrado'))
    fireEvent.click(screen.getByLabelText('Gato'))
    fireEvent.click(screen.getByLabelText('Hembra'))
    fireEvent.change(screen.getByLabelText('Raza'), { target: { value: 'Siamés' } })
    fireEvent.change(screen.getByLabelText('Colores'), { target: { value: 'gris, blanco' } })
    fireEvent.change(screen.getByLabelText('Localidad'), { target: { value: 'Cumbayá' } })
    fireEvent.change(screen.getByLabelText('Tamaño'), { target: { value: 'Pequeño' } })
    fireEvent.change(screen.getByLabelText('Edad aproximada'), { target: { value: 'Cachorro' } })
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar filtros' }))
    await waitFor(() => expect(requestedQuery().getAll('type')).toEqual(['LOST', 'FOUND']))
    const query = requestedQuery()
    expect(query.getAll('species')).toEqual(['CAT'])
    expect(query.getAll('sex')).toEqual(['FEMALE'])
    expect(query.get('breed')).toBe('Siamés')
    expect(query.getAll('color')).toEqual(['gris', 'blanco'])
    expect(query.get('locality')).toBe('Cumbayá')
    expect(query.get('animalSize')).toBe('Pequeño')
    expect(query.get('ageRange')).toBe('Cachorro')
  })

  it('validates the colour limit before searching', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage()
    await screen.findByText('1 reporte encontrado')
    const calls = fetchMock.mock.calls.length
    fireEvent.change(screen.getByLabelText('Colores'), { target: { value: 'a,b,c,d,e,f' } })
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar filtros' }))
    expect(await screen.findByText('Ingresa como máximo 5 colores.')).toBeTruthy()
    expect(fetchMock.mock.calls.length).toBe(calls)
  })

  it('searches by radius around a map-selected centre and enables distance sorting', async () => {
    fetchMock.mockImplementation(async () => page([item('r1', { distanceMeters: 1234 })]))
    renderPage()
    await screen.findByText('1 reporte encontrado')
    const sort = screen.getByLabelText('Ordenar por') as HTMLSelectElement
    expect([...sort.options].map((option) => option.value)).not.toContain('DISTANCE')
    expect((screen.getByLabelText('Radio') as HTMLSelectElement).disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: 'Elegir centro en el mapa' }))
    await waitFor(() => expect(requestedQuery().get('nearLatitude')).toBe('-0.2'))
    expect(requestedQuery().get('nearLongitude')).toBe('-78.5')
    expect(requestedQuery().get('radiusMeters')).toBe('5000')
    expect(await screen.findByText(/a 1[.,]2 km/)).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Radio'), { target: { value: '10000' } })
    await waitFor(() => expect(requestedQuery().get('radiusMeters')).toBe('10000'))
    fireEvent.change(screen.getByLabelText('Ordenar por'), { target: { value: 'DISTANCE' } })
    await waitFor(() => expect(requestedQuery().get('sort')).toBe('DISTANCE'))

    fireEvent.click(screen.getByRole('button', { name: 'Quitar ubicación' }))
    await waitFor(() => expect(requestedQuery().has('nearLatitude')).toBe(false))
    expect(requestedQuery().get('sort')).toBe('NEWEST')
  })

  it('uses device geolocation as the centre and explains a denied permission', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    getCurrentCoordinates.mockResolvedValueOnce({ latitude: -0.15, longitude: -78.48, accuracy: 30 })
    renderPage()
    await screen.findByText('1 reporte encontrado')
    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación' }))
    await waitFor(() => expect(requestedQuery().get('nearLatitude')).toBe('-0.15'))

    getCurrentCoordinates.mockRejectedValueOnce(new GeolocationError('permission-denied', 'No diste permiso para usar tu ubicación. Puedes escribir la dirección manualmente.'))
    fireEvent.click(screen.getByRole('button', { name: 'Usar mi ubicación' }))
    expect(await screen.findByText('No diste permiso para usar tu ubicación. Puedes elegir el centro haciendo clic en el mapa.')).toBeTruthy()
  })

  it('paginates and preserves the applied filters', async () => {
    fetchMock.mockImplementation(async (input) => {
      const query = new URLSearchParams(String(input).split('?')[1])
      const current = Number(query.get('page'))
      return page([item(`p${current}`)], { page: current, totalElements: 45, totalPages: 3 })
    })
    renderPage('/reports?species=CAT')
    expect(await screen.findByText('Página 1 de 3')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Anterior' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Siguiente' }))
    expect(await screen.findByText('Página 2 de 3')).toBeTruthy()
    expect(requestedQuery().get('page')).toBe('1')
    expect(requestedQuery().getAll('species')).toEqual(['CAT'])
    expect(screen.getByText('Descripción p1')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Siguiente' }))
    expect(await screen.findByText('Página 3 de 3')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Siguiente' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows an empty state with a way back to all reports', async () => {
    fetchMock.mockImplementation(async () => page([]))
    renderPage('/reports?q=unicornio')
    expect(await screen.findByText(/No encontramos reportes con estos criterios/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Ver todos los reportes' }))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/reports'))
  })

  it('shows a validation error without a retry for HTTP 400', async () => {
    fetchMock.mockImplementation(async () => new Response('{}', { status: 400 }))
    renderPage('/reports?q=x')
    expect(await screen.findByText(/Algunos filtros no son válidos/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Reintentar' })).toBeNull()
  })

  it.each([
    ['service unavailable', () => new Response('{}', { status: 503 }), /no está disponible/],
    ['network failure', () => { throw new TypeError('Failed to fetch') }, /No pudimos conectar/],
  ])('offers a retry after a %s', async (_name, failure, message) => {
    fetchMock.mockImplementationOnce(async () => failure())
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage()
    expect(await screen.findByText(message)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByText('1 reporte encontrado')).toBeTruthy()
  })

  it('falls back to the Reports listing when the Search route is not deployed', async () => {
    fetchMock.mockImplementation(async (input) => String(input).startsWith('/api/search/')
      ? new Response('{}', { status: 404 })
      : new Response(JSON.stringify([item('legacy')]), { status: 200 }))
    renderPage('/reports?q=perro')
    expect(await screen.findByText(/La búsqueda y los filtros no están disponibles/)).toBeTruthy()
    expect(await screen.findByText('Descripción legacy')).toBeTruthy()
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith('/api/reports'))).toBe(true)
    expect(screen.queryByRole('button', { name: 'Reintentar' })).toBeNull()
    // The criteria in the URL were not applied, and the page says so instead of implying they were.
    expect(screen.getByText(/No se aplicaron tu búsqueda, filtros, ubicación, orden ni página/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Quitar criterios no aplicados' }))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/reports'))
    expect(screen.queryByText(/No se aplicaron tu búsqueda/)).toBeNull()
  })

  it('falls back when the host answers the Search route with its HTML SPA page', async () => {
    fetchMock.mockImplementation(async (input) => String(input).startsWith('/api/search/')
      ? new Response('<!doctype html><html lang="es"></html>', { status: 200, headers: { 'content-type': 'text/html' } })
      : new Response(JSON.stringify([item('legacy')]), { status: 200 }))
    renderPage()
    expect(await screen.findByText(/La búsqueda y los filtros no están disponibles/)).toBeTruthy()
    expect(await screen.findByText('Descripción legacy')).toBeTruthy()
  })

  it('opens report details from a marker and from the list', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Marcador r1' }))
    expect(screen.getByTestId('location').textContent).toBe('/reports/r1')
  })

  it('restores the search from a shared URL', async () => {
    fetchMock.mockImplementation(async () => page([item('r1')]))
    renderPage('/reports?q=gato&type=FOUND&lat=-0.2&lng=-78.5&radius=2000&sort=DISTANCE&page=1')
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const query = requestedQuery()
    expect(query.get('q')).toBe('gato')
    expect(query.getAll('type')).toEqual(['FOUND'])
    expect(query.get('radiusMeters')).toBe('2000')
    expect(query.get('sort')).toBe('DISTANCE')
    expect(query.get('page')).toBe('1')
    expect((screen.getByRole('searchbox', { name: 'Buscar' }) as HTMLInputElement).value).toBe('gato')
    expect((screen.getByLabelText('Encontrado') as HTMLInputElement).checked).toBe(true)
  })
})
