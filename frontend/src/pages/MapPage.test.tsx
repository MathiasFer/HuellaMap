// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useEffect } from 'react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MapBounds, MapDensity, MapGroup, MapReports } from '../api'
import type { MapPosition, MapView, MapViewport } from '../map/mapCriteria'
import MapPage from './MapPage'

vi.mock('../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue('token'),
}))

const bounds: MapBounds = { west: -78.5, south: -0.2, east: -78.4, north: -0.1 }

// Leaflet needs a real layout engine; the browser test covers it. The double exposes its contract.
vi.mock('../components/map/ExploreMap', () => ({
  default: function MapDouble({ view, groups = [], cells = [], focus, onMove, onOpenPlace, onOpenReport }: {
    view: MapView
    groups?: MapGroup[]
    cells?: MapDensity['cells']
    focus: { bounds: MapBounds } | null
    onMove: (viewport: MapViewport, position: MapPosition) => void
    onOpenPlace: (place: MapGroup) => void
    onOpenReport: (id: string) => void
  }) {
    const move = (zoom: number) => onMove({ bounds, zoom }, { latitude: -0.15, longitude: -78.45, zoom })
    useEffect(() => { move(12) }, []) // eslint-disable-line react-hooks/exhaustive-deps
    return (
      <div data-testid="map" data-view={view} data-cells={cells.length} data-focus={focus ? focus.bounds.west : ''}>
        <button type="button" onClick={() => move(15)}>Acercar mapa</button>
        {groups.map((group) => (
          <button
            key={`${group.latitude},${group.longitude}`}
            type="button"
            onClick={() => group.count === 1 ? onOpenReport(group.reports[0]!.id) : onOpenPlace(group)}
          >
            Punto {group.count}
          </button>
        ))}
      </div>
    )
  },
}))

const fetchMock = vi.fn<typeof fetch>()
const pin = (id: string) => ({ id, type: 'LOST' as const, species: 'DOG' as const, locality: 'La Mariscal', publishedAt: '2026-12-10T15:00:00Z' })
let reports: MapReports
let density: MapDensity

function answer(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function LocationProbe() {
  const location = useLocation()
  return <output data-testid="location">{location.pathname + location.search}|{JSON.stringify(location.state)}</output>
}

function open(path = '/map') {
  render(
    <MemoryRouter initialEntries={[path]}>
      <LocationProbe />
      <Routes>
        <Route path="/map" element={<MapPage />} />
        <Route path="*" element={<p>Otra página</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

const requests = (path: string) => fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith(`/api/map/${path}?`))
const lastQuery = () => new URLSearchParams(requests('reports').at(-1)!.split('?')[1])

beforeEach(() => {
  reports = {
    total: 4,
    groups: [
      { latitude: -0.18, longitude: -78.48, count: 1, reports: [pin('r-1')] },
      { latitude: -0.19, longitude: -78.47, count: 3, reports: [pin('r-2'), pin('r-3'), pin('r-4')] },
    ],
  }
  density = { minimumReports: 5, withheld: true, cells: [{ bounds, count: 7 }], topAreas: [{ locality: 'Cumbayá', count: 7, bounds }] }
  fetchMock.mockImplementation(async (url) => answer(String(url).startsWith('/api/map/reports') ? reports : density))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  fetchMock.mockReset()
})

describe('MapPage', () => {
  it('asks for the visible area without a session token and links to the reports', async () => {
    open('/map?type=LOST&from=2026-12-01')
    expect(await screen.findByText('4 reportes activos en la zona visible.')).toBeTruthy()
    expect(Object.fromEntries(lastQuery())).toEqual({
      west: '-78.5', south: '-0.2', east: '-78.4', north: '-0.1', zoom: '12', type: 'LOST', publishedFrom: '2026-12-01',
    })
    expect(new Headers(fetchMock.mock.calls[0]![1]?.headers).has('Authorization')).toBe(false)
    expect(screen.getAllByRole('link', { name: 'Perdido: Perro en La Mariscal' })).toHaveLength(4)
    fireEvent.click(screen.getByText('Punto 1'))
    expect(screen.getByTestId('location').textContent).toBe(
      '/reports/r-1|{"from":"/map?type=LOST&from=2026-12-01&lat=-0.15&lng=-78.45&zoom=12"}')
  })

  it('explains that the period filters active reports, and never offers a source filter', async () => {
    open()
    await screen.findByText(/en la zona visible/)
    expect(screen.getByText('Reportes activos publicados entre')).toBeTruthy()
    expect(screen.getByText(/los casos cerrados o vencidos no aparecen/)).toBeTruthy()
    expect(screen.queryByText(/origen/i)).toBeNull()
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-12-20' } })
    await waitFor(() => expect(lastQuery().get('publishedFrom')).toBe('2026-12-20'))
    const before = fetchMock.mock.calls.length
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '2026-12-01' } })
    expect(screen.getByRole('alert').textContent).toContain('no puede ser posterior')
    expect(fetchMock.mock.calls.length).toBe(before)
  })

  it('shows the heatmap with its legend, its privacy note and the top areas', async () => {
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Mapa de calor' }))
    expect(await screen.findByText(/las zonas con menos de 5 reportes no se colorean/)).toBeTruthy()
    expect(screen.getByTestId('map').dataset).toMatchObject({ view: 'heat', cells: '1' })
    expect(screen.getByText('5 a 9')).toBeTruthy()
    expect(screen.getByTestId('location').textContent).toContain('view=heat')
    fireEvent.click(screen.getByRole('button', { name: 'Cumbayá' }))
    expect(screen.getByTestId('map').dataset.focus).toBe('-78.5')
  })

  it('refreshes while visible, and a closed report leaves the open list', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    open()
    fireEvent.click(await screen.findByText('Punto 3'))
    expect(screen.getByRole('heading', { name: 'Reportes en este lugar' })).toBeTruthy()
    expect(screen.getAllByRole('link')).toHaveLength(3)

    reports = { total: 3, groups: [reports.groups[0]!, { ...reports.groups[1]!, count: 2, reports: reports.groups[1]!.reports.slice(1) }] }
    await act(() => vi.advanceTimersByTimeAsync(15_000))
    await waitFor(() => expect(screen.getAllByRole('link')).toHaveLength(2))

    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const before = fetchMock.mock.calls.length
    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(fetchMock.mock.calls.length).toBe(before)
    vi.restoreAllMocks()
  })

  it('keeps the last data when an update fails and recovers on retry', async () => {
    open()
    await screen.findByText('4 reportes activos en la zona visible.')
    fetchMock.mockImplementation(async () => answer({}, 503))
    fireEvent.click(screen.getByText('Acercar mapa'))
    expect((await screen.findByRole('alert')).textContent).toContain('Mostramos los últimos datos recibidos')
    expect(screen.getByText('Punto 3')).toBeTruthy()
    fetchMock.mockImplementation(async (url) => answer(String(url).startsWith('/api/map/reports') ? reports : density))
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('says that the map is unavailable where the service is not deployed', async () => {
    fetchMock.mockImplementation(async () => new Response('<!doctype html>', { status: 200 }))
    open()
    expect((await screen.findByRole('alert')).textContent).toContain('no está disponible')
    expect(screen.getByRole('link', { name: 'Ver la lista de reportes' })).toBeTruthy()
  })
})
