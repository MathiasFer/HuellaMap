// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { useRoutes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeToken } from '../analytics/testFixtures'
import { AuthContext, type AuthContextValue } from '../auth/AuthContext'

const signIn = vi.hoisted(() => vi.fn().mockResolvedValue(undefined))
const saveFile = vi.hoisted(() => vi.fn().mockResolvedValue(undefined))
vi.mock('../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue('token'),
  getAccountConsoleUrl: () => 'https://identity.example/account/',
  signIn, signOut: vi.fn(),
}))
vi.mock('../platform/platform', async (original) => ({ ...await original<typeof import('../platform/platform')>(), saveFile }))

import { appRoutes } from '../appRoutes'

const ORG = '10000000-0000-4000-8000-000000000001'
const ME = '20000000-0000-4000-8000-000000000001'
const OTHER = '20000000-0000-4000-8000-000000000002'
const AUD = ['reports-service', 'organization-service']
const organization = {
  id: ORG, name: 'Refugio Sintético', kind: 'SHELTER', locality: 'Quito', website: null, about: null, status: 'APPROVED',
  webhookConfigured: false, createdAt: '2026-12-30T12:00:00Z',
}
const batch = {
  id: '30000000-0000-4000-8000-000000000001', status: 'COMPLETED', total: 3, created: 2, rejected: 1, pending: 0,
  createdAt: '2026-12-30T12:00:00Z', finishedAt: '2026-12-30T12:01:00Z',
}
const ready = {
  id: '40000000-0000-4000-8000-000000000001', status: 'READY', items: 2, truncated: false, createdAt: '2026-12-30T12:00:00Z', finishedAt: null,
  filters: { types: ['FOUND'], species: ['CAT'], locality: 'Tumbaco', publishedFrom: null, publishedTo: null },
}
const members = [{ accountId: ME, role: 'OWNER', joinedAt: '2026-12-30T12:00:00Z' }, { accountId: OTHER, role: 'MEMBER', joinedAt: '2026-12-30T12:00:00Z' }]

let answers: Record<string, unknown>
const fetchMock = vi.fn<typeof fetch>()
const calls = (method: string) => fetchMock.mock.calls.filter(([, init]) => (init?.method ?? 'GET') === method)

function App() {
  return useRoutes(appRoutes)
}

function show(path: string, roles: string[], aud: string[] = AUD) {
  const user = { access_token: fakeToken({ aud, realm_access: { roles } }), profile: { sub: ME, name: 'Ana' } }
  const auth = {
    user, loading: false, error: '', signingOut: false, setUser: vi.fn(), setLoading: vi.fn(), setError: vi.fn(), setSigningOut: vi.fn(),
  } as unknown as AuthContextValue
  return render(<AuthContext.Provider value={auth}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></AuthContext.Provider>)
}

beforeEach(() => {
  answers = {
    [`GET /${ORG}`]: organization,
    [`GET /${ORG}/members`]: members,
    [`GET /${ORG}/quota`]: { BATCHES: { used: 1, limit: 20 }, BATCH_ROWS: { used: 2, limit: 1000 }, EXPORTS: { used: 0, limit: 20 } },
    [`GET /${ORG}/batches`]: [batch],
    [`GET /${ORG}/exports`]: [ready],
    'GET /mine': [organization],
  }
  fetchMock.mockReset().mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'https://web.example')
    const answer = answers[`${init?.method ?? 'GET'} ${url.pathname.replace('/api/organizations', '')}`]
    if (answer instanceof Response) return answer.clone()
    return answer === undefined ? new Response('{"code":"NOT_FOUND"}', { status: 404 }) : new Response(JSON.stringify(answer))
  })
  vi.stubGlobal('fetch', fetchMock)
  signIn.mockClear()
  saveFile.mockClear()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('organization navigation', () => {
  it.each([[['USER'], false, false], [['USER', 'ORGANIZATION'], true, false], [['ADMIN'], false, true]])(
    'offers each section only to its role: %s', async (roles, organizationLink, adminLink) => {
      show('/organizations', roles)
      await screen.findByText('Refugio Sintético')
      const nav = within(screen.getByRole('navigation', { name: 'Navegación principal' }))
      expect(Boolean(nav.queryByRole('link', { name: 'Organización' }))).toBe(organizationLink)
      expect(Boolean(nav.queryByRole('link', { name: 'Administración' }))).toBe(adminLink)
      expect(nav.getByRole('link', { name: 'Mapa' })).toBeTruthy()
    })

  it('asks to confirm the access and keeps the scope of Analytics', async () => {
    answers['GET /mine'] = new Response('', { status: 401 })
    show('/organizations', ['USER'], ['reports-service', 'analytics-service'])
    fireEvent.click(await screen.findByRole('button', { name: 'Confirmar acceso' }))
    expect(signIn).toHaveBeenCalledWith('/organizations', undefined, ['analytics-service-audience', 'organization-service-audience'])
  })

  it('says that the section is not available when the host answers with the web page', async () => {
    answers['GET /mine'] = new Response('<!doctype html>')
    show('/organizations', ['USER'])
    expect(await screen.findByText(/todavía no está disponible en este entorno/)).toBeTruthy()
  })
})

describe('organization operations', () => {
  it('hides batches and exports from a member without the role', async () => {
    show(`/organizations/${ORG}?seccion=lotes`, ['USER'])
    expect(await screen.findByText(/todavía no tiene el rol de organización/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Lotes' })).toBeNull()
    expect(fetchMock.mock.calls.some(([url]) => /batches|exports|quota/.test(String(url)))).toBe(false)
  })

  it('hides them also while the organization is pending', async () => {
    answers[`GET /${ORG}`] = { ...organization, status: 'PENDING' }
    show(`/organizations/${ORG}`, ['ORGANIZATION'])
    expect(await screen.findByText(/La solicitud está en revisión/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Exportaciones' })).toBeNull()
  })

  it('repeats a failed upload with the same identifier and explains the wrong rows', async () => {
    const put = { status: 503 }
    fetchMock.mockImplementationOnce(fetchMock.getMockImplementation()!)
    const normal = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (input, init) => {
      if (init?.method === 'PUT') return new Response(JSON.stringify(put.status === 503 ? {} : batch), { status: put.status })
      if (String(input).includes('/rows?')) return new Response(JSON.stringify([{ row: 21, status: 'REJECTED', reportId: null, errors: [{ field: 'type', code: 'NOT_ALLOWED' }] }]))
      return normal(input, init)
    })
    show(`/organizations/${ORG}`, ['ORGANIZATION'])
    const input = await screen.findByLabelText('Archivo CSV')
    await userEvent.upload(input, new File(['type\nLOST'], 'lote.csv', { type: 'text/csv' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enviar lote' }))
    expect(await screen.findByText(/no está disponible en este momento/)).toBeTruthy()
    put.status = 202
    fireEvent.click(screen.getByRole('button', { name: 'Enviar lote' }))
    expect(await screen.findByText(/Recibimos el archivo/)).toBeTruthy()
    const urls = calls('PUT').map(([url]) => String(url))
    expect(urls).toHaveLength(2)
    expect(urls[0]).toBe(urls[1])

    const details = (await screen.findByText('Ver filas con errores')).closest('details')!
    details.open = true
    fireEvent(details, new Event('toggle'))
    expect(await screen.findByText(/tipo: el valor no es admitido/)).toBeTruthy()
  })

  it('continues a stopped batch with its own identifier', async () => {
    answers[`GET /${ORG}/batches`] = [{ ...batch, status: 'FAILED' }]
    answers[`PUT /${ORG}/batches/${batch.id}`] = batch
    show(`/organizations/${ORG}`, ['ORGANIZATION'])
    fireEvent.click(await screen.findByRole('button', { name: 'Continuar este lote' }))
    await userEvent.upload(screen.getByLabelText('Archivo CSV'), new File(['x'], 'lote.csv', { type: 'text/csv' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enviar lote' }))
    await waitFor(() => expect(calls('PUT')).toHaveLength(1))
    expect(String(calls('PUT')[0]![0])).toContain(batch.id)
  })

  it('sends the filters of an export and saves the file', async () => {
    answers[`POST /${ORG}/exports`] = { ...ready, status: 'QUEUED' }
    answers[`GET /${ORG}/exports/${ready.id}/file`] = new Response('id\n1', { headers: { 'Content-Type': 'text/csv' } })
    show(`/organizations/${ORG}?seccion=exportaciones`, ['ORGANIZATION'])
    fireEvent.click(await screen.findByLabelText('Encontrado'))
    fireEvent.click(screen.getByLabelText('Gato'))
    fireEvent.change(screen.getByLabelText('Publicados desde'), { target: { value: '2026-12-31' } })
    fireEvent.change(screen.getByLabelText('Publicados hasta'), { target: { value: '2026-12-01' } })
    fireEvent.click(screen.getByRole('button', { name: 'Pedir exportación' }))
    expect(await screen.findByText(/no puede ser posterior/)).toBeTruthy()
    expect(calls('POST')).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('Publicados hasta'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Pedir exportación' }))
    await screen.findByText(/Estamos preparando/)
    expect(JSON.parse(String(calls('POST')[0]![1]!.body))).toEqual({
      types: ['FOUND'], species: ['CAT'], locality: null, publishedFrom: '2026-12-31', publishedTo: null,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Descargar CSV' }))
    await waitFor(() => expect(saveFile).toHaveBeenCalledWith(`huellamap-${ready.id}.csv`, expect.anything()))
  })

  it('gives the management of members only to owners', async () => {
    answers[`GET /${ORG}/members`] = [{ ...members[0], role: 'MEMBER' }, { ...members[1], role: 'OWNER' }]
    show(`/organizations/${ORG}?seccion=miembros`, ['ORGANIZATION'])
    expect(await screen.findByRole('button', { name: 'Salir de la organización' })).toBeTruthy()
    for (const name of ['Quitar', 'Hacer responsable', 'Crear invitación']) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('asks before removing a member', async () => {
    answers[`DELETE /${ORG}/members/${OTHER}`] = new Response(null, { status: 204 })
    show(`/organizations/${ORG}?seccion=miembros`, ['ORGANIZATION'])
    fireEvent.click(await screen.findByRole('button', { name: 'Quitar' }))
    expect(calls('DELETE')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Confirmar que quiero quitarla' }))
    await waitFor(() => expect(calls('DELETE')).toHaveLength(1))
  })
})

describe('organization approval', () => {
  it('is only for administrators', async () => {
    show('/admin/organizations', ['ORGANIZATION'])
    expect(await screen.findByText(/solo para administradores/)).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('needs a reason and sends the decision', async () => {
    answers['GET /admin'] = [{ ...organization, status: 'PENDING', website: 'javascript:alert(1)' }]
    answers[`PUT /admin/${ORG}/status`] = organization
    show('/admin/organizations', ['ADMIN'])
    const approve = await screen.findByRole('button', { name: 'Aprobar' }) as HTMLButtonElement
    expect(document.querySelector('a[href^="javascript"]')).toBeNull()
    expect(approve.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), { target: { value: 'Documentos revisados' } })
    fireEvent.click(approve)
    expect(await screen.findByText('Refugio Sintético: aprobada.')).toBeTruthy()
    expect(JSON.parse(String(calls('PUT')[0]![1]!.body))).toEqual({ status: 'APPROVED', reason: 'Documentos revisados' })
  })
})
