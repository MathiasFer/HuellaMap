// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { User } from 'oidc-client-ts'
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { signIn } from '../auth'
import { AuthContext, type AuthContextValue } from '../auth/AuthContext'
import RequireAuth from '../auth/RequireAuth'
import MainLayout from '../components/MainLayout'
import {
  ADMIN_TOKEN,
  dashboardFixture,
  NOTICE,
  ORGANIZATION_TOKEN,
  ORGANIZATION_WITHOUT_AUDIENCE,
  TOKEN_WITHOUT_ROLE,
  USER_WITHOUT_AUDIENCE,
  USER_TOKEN,
} from '../analytics/testFixtures'
import AnalyticsPage from './AnalyticsPage'

const tokenHolder = vi.hoisted(() => ({ current: '' }))

vi.mock('../auth', () => ({
  getAccessToken: vi.fn(async () => tokenHolder.current),
  getOptionalAccessToken: vi.fn(async () => tokenHolder.current),
  getAccountConsoleUrl: () => 'http://localhost/account/',
  signIn: vi.fn(async () => undefined),
  signOut: vi.fn(async () => undefined),
}))

const fetchMock = vi.fn<typeof fetch>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function lastQuery(): URLSearchParams {
  const url = String(fetchMock.mock.calls.at(-1)![0])
  expect(url.startsWith('/api/analytics/reports/dashboard?')).toBe(true)
  return new URLSearchParams(url.split('?')[1])
}

function LocationProbe() {
  const location = useLocation()
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>
}

function renderApp(url: string, token: string | null) {
  tokenHolder.current = token ?? ''
  const auth: AuthContextValue = {
    user: token ? ({ access_token: token, expired: false, profile: { name: 'Ana Prueba' } } as unknown as User) : null,
    loading: false,
    error: '',
    signingOut: false,
    setUser: vi.fn(),
    setLoading: vi.fn(),
    setError: vi.fn(),
    setSigningOut: vi.fn(),
  }
  const router = createMemoryRouter([
    {
      path: '/',
      element: <><MainLayout /><LocationProbe /></>,
      children: [
        { path: 'analytics', element: <RequireAuth><AnalyticsPage /></RequireAuth> },
        { path: 'login', element: <p>Pantalla de inicio de sesión</p> },
        { path: 'reports', element: <p>Reportes</p> },
      ],
    },
  ], { initialEntries: [url] })
  return render(<AuthContext.Provider value={auth}><RouterProvider router={router} /></AuthContext.Provider>)
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  vi.mocked(signIn).mockClear()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('analytics access', () => {
  it('redirects an anonymous visitor to login and keeps the destination', async () => {
    renderApp('/analytics?granularity=MONTH', null)
    expect(await screen.findByText('Pantalla de inicio de sesión')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.queryByRole('link', { name: 'Estadísticas' })).toBeNull()
  })

  it('shows an access-denied state to an account without a role, without calling the service', async () => {
    renderApp('/analytics', TOKEN_WITHOUT_ROLE)
    expect(await screen.findByText('No tienes acceso a las estadísticas de reportes.')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.queryByRole('link', { name: 'Estadísticas' })).toBeNull()
  })

  it.each([['USER', USER_TOKEN], ['ORGANIZATION', ORGANIZATION_TOKEN], ['ADMIN', ADMIN_TOKEN]])('offers navigation to %s users', async (_role, token) => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', token)
    expect(await screen.findByRole('link', { name: 'Estadísticas' })).toBeTruthy()
    expect(await screen.findByText('Resumen')).toBeTruthy()
  })

  it('treats a service 403 as authoritative even when the token claims a role', async () => {
    fetchMock.mockImplementation(async () => json({}, 403))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText('No tienes acceso a las estadísticas de reportes.')).toBeTruthy()
  })

  it.each([['USER', USER_WITHOUT_AUDIENCE], ['ORGANIZATION', ORGANIZATION_WITHOUT_AUDIENCE]])('asks %s for a fresh PKCE sign-in with the analytics audience scope when the token lacks it', async (_role, token) => {
    fetchMock.mockImplementation(async () => { throw new TypeError('Failed to fetch') })
    renderApp('/analytics?granularity=MONTH', token)
    fireEvent.click(await screen.findByRole('button', { name: 'Confirmar acceso' }))
    expect(signIn).toHaveBeenCalledWith('/analytics?granularity=MONTH', undefined, ['analytics-service-audience'])
  })

  it('offers sign-in again after a 401 with a correct audience', async () => {
    fetchMock.mockImplementation(async () => json({}, 401))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText(/Tu sesión expiró/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Iniciar sesión' })).toBeTruthy()
  })
})

describe('analytics dashboard', () => {
  it('renders the summary, trend, distributions, notice and the range returned by the API', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText('128')).toBeTruthy()
    expect(screen.getByText(/Del 1 de octubre de 2026 al 31 de diciembre de 2026 \(America\/Guayaquil\)/)).toBeTruthy()
    expect(screen.getByText(/Tasa: 23,4 %/)).toBeTruthy()
    expect(screen.getByText('2,2 días')).toBeTruthy()
    expect(screen.getByText('p90: 12,5 días')).toBeTruthy()
    expect(screen.getByText('Reencuentro')).toBeTruthy()
    expect(screen.getByRole('img', { name: /Gráfico de tendencia/ })).toBeTruthy()
    expect(screen.getByText('Por localidad')).toBeTruthy()
    expect(screen.getByText('Otras localidades')).toBeTruthy()
    expect(screen.getByText(NOTICE)).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Datos completos' })).toBeTruthy()
    expect(Object.fromEntries(lastQuery())).toEqual({ granularity: 'WEEK' })
  })

  it('shows withheld values as reserved, never as zero, and draws no bar for them', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    await screen.findByText('Resumen')
    expect(screen.getByText(/2 cifras aparecen como «Reservado»/)).toBeTruthy()
    const localityRow = screen.getByRole('rowheader', { name: 'Cumbayá' }).closest('tr')!
    expect(within(localityRow).queryByText('0')).toBeNull()
    expect(within(localityRow).getAllByText('Reservado').length).toBeGreaterThan(0)
    expect(localityRow.querySelector('.bar')).toBeNull()
    const statusList = screen.getByText('Vigencia desconocida').closest('div')!
    expect(within(statusList).getByText('Reservado')).toBeTruthy()
    // The trend table lists the withheld November resolutions as reserved.
    const november = screen.getByRole('rowheader', { name: 'noviembre de 2026' }).closest('tr')!
    expect(within(november).getByText('Reservado')).toBeTruthy()
  })

  it('shows no figures at all for a suppressed cohort', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture({ privacy: { suppressed: true, minimumGroupSize: 5, withheldValues: 0 }, data: null })))
    renderApp('/analytics?locality=Pifo', ORGANIZATION_TOKEN)
    expect(await screen.findByText('No mostramos cifras para esta selección.')).toBeTruthy()
    expect(screen.getByText(/menos de 5 reportes/)).toBeTruthy()
    expect(screen.queryByText('Resumen')).toBeNull()
    expect(screen.queryByRole('img', { name: /Gráfico de tendencia/ })).toBeNull()
    expect(screen.queryByText(/^0$/)).toBeNull()
  })

  it('labels incomplete history, open quarantine, minimal data and service warnings', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture({
      dataStatus: {
        complete: false,
        historyFromBeginning: false,
        currentIntegrity: false,
        openQuarantine: 3,
        minimalDataReports: 12,
        warnings: ['Los indicadores de resolución no están disponibles para reportes antiguos.'],
      },
    })))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByRole('heading', { name: 'Datos incompletos' })).toBeTruthy()
    expect(screen.getByText(/historial no está completo/)).toBeTruthy()
    expect(screen.getByText(/Hay 3 eventos en cuarentena/)).toBeTruthy()
    expect(screen.getByText(/12 reportes solo tienen datos mínimos/)).toBeTruthy()
    expect(screen.getByText('Los indicadores de resolución no están disponibles para reportes antiguos.')).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Datos completos' })).toBeNull()
  })

  it('applies month range, granularity and single-valued filters through the URL', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    await screen.findByText('Resumen')
    fireEvent.change(screen.getByLabelText('Desde (mes)'), { target: { value: '2026-02' } })
    fireEvent.change(screen.getByLabelText('Hasta (mes)'), { target: { value: '2026-02' } })
    fireEvent.change(screen.getByLabelText('Agrupar por'), { target: { value: 'DAY' } })
    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'LOST' } })
    fireEvent.change(screen.getByLabelText('Especie'), { target: { value: 'DOG' } })
    fireEvent.change(screen.getByLabelText('Localidad'), { target: { value: ' Quito ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }))
    await waitFor(() => expect(lastQuery().get('from')).toBe('2026-02-01'))
    expect(Object.fromEntries(lastQuery())).toEqual({
      granularity: 'DAY', from: '2026-02-01', to: '2026-02-28', type: 'LOST', species: 'DOG', locality: 'Quito',
    })
    expect(screen.getByTestId('location').textContent).toBe('/analytics?from=2026-02&to=2026-02&granularity=DAY&type=LOST&species=DOG&locality=Quito')
  })

  it('rejects an incomplete or reversed range without calling the service', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    await screen.findByText('Resumen')
    const calls = fetchMock.mock.calls.length
    fireEvent.change(screen.getByLabelText('Desde (mes)'), { target: { value: '2026-05' } })
    fireEvent.change(screen.getByLabelText('Hasta (mes)'), { target: { value: '2026-01' } })
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }))
    expect(await screen.findByText('El mes inicial no puede ser posterior al mes final.')).toBeTruthy()
    expect(fetchMock.mock.calls.length).toBe(calls)
  })

  it('shows a validation message for HTTP 400', async () => {
    fetchMock.mockImplementation(async () => json({}, 400))
    renderApp('/analytics?from=2026-01&to=2026-02', ORGANIZATION_TOKEN)
    expect(await screen.findByText(/Los filtros no son válidos/)).toBeTruthy()
  })

  it('retries after the service is unavailable', async () => {
    fetchMock.mockImplementationOnce(async () => json({}, 503))
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText(/no está disponible/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByText('Resumen')).toBeTruthy()
  })

  it('explains when the analytics route is not deployed', async () => {
    fetchMock.mockImplementation(async () => json({}, 404))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText('Las estadísticas todavía no están disponibles en este entorno.')).toBeTruthy()
  })

  it('treats an HTML SPA page on the analytics route as not deployed', async () => {
    fetchMock.mockImplementation(async () => new Response('<!doctype html><html></html>', { status: 200, headers: { 'content-type': 'text/html' } }))
    renderApp('/analytics', ORGANIZATION_TOKEN)
    expect(await screen.findByText('Las estadísticas todavía no están disponibles en este entorno.')).toBeTruthy()
  })

  it('shows a tooltip for the hovered period', async () => {
    fetchMock.mockImplementation(async () => json(dashboardFixture()))
    const { container } = renderApp('/analytics', ORGANIZATION_TOKEN)
    await screen.findByText('Resumen')
    const hits = container.querySelectorAll('.chart-hit')
    expect(hits).toHaveLength(3)
    fireEvent.mouseEnter(hits[1]!)
    const tooltip = container.querySelector('.chart-tooltip') as HTMLElement
    expect(tooltip.textContent).toContain('noviembre de 2026')
    expect(tooltip.textContent).toContain('Creados: 44')
    expect(tooltip.textContent).toContain('Resoluciones: Reservado')
  })
})
