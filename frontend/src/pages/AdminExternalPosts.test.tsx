// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useRoutes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeToken } from '../analytics/testFixtures'
import { AuthContext, type AuthContextValue } from '../auth/AuthContext'
import { actionsFor, readReportId, reasonTexts, type ExternalPost } from '../moderation/externalPosts'

vi.mock('../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue('token'),
  getAccountConsoleUrl: () => 'https://identity.example/account/',
  signIn: vi.fn(), signOut: vi.fn(),
}))
// Leaflet and the geocoder have their own tests.
vi.mock('../components/location/PetLocationPicker', () => ({
  default: ({ onChange }: { onChange: (value: unknown) => void }) => (
    <button type="button" onClick={() => onChange({ address: '', latitude: null, longitude: null, accuracyMeters: null })}>Borrar lugar</button>
  ),
}))

import { appRoutes } from '../appRoutes'

const POST = '50000000-0000-4000-8000-000000000001'
const REPORT = '60000000-0000-4000-8000-000000000001'
const base: ExternalPost = {
  postId: POST, revision: 3, state: 'PENDING', needsReview: true, result: 'PROBABLE_DUPLICATE', duplicateOf: null,
  reasons: ['suspected_duplicate', 'enrichment_uncertain_type', 'enrichment_unknown_species', 'policy_disabled'],
  matches: [{ kind: 'NATIVE', id: REPORT, result: 'PROBABLE_DUPLICATE', score: 0.9, conflicts: ['size'] }],
  proposal: { type: 'LOST', species: 'DOG', sex: null, size: null, ageRange: null, colors: [], description: 'Perrita café', locality: 'La Carolina', latitude: -0.18, longitude: -78.48 },
  sources: [
    { platform: 'FACEBOOK', url: 'https://www.facebook.com/groups/1/posts/2/', name: 'Grupo sintético', publishedAt: '2026-12-29T12:00:00Z' },
    { platform: 'OTHER', url: 'javascript:alert(1)', publishedAt: '2026-12-29T12:00:00Z' },
  ],
  receivedAt: '2026-12-30T12:00:00Z', decisions: [],
}
let post: ExternalPost
let decisionStatus: number
const fetchMock = vi.fn<typeof fetch>()
const sent = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST').map(([, init]) => JSON.parse(String(init!.body)) as unknown)

function App() {
  return useRoutes(appRoutes)
}

function show(path: string, roles = ['ADMIN']) {
  const user = { access_token: fakeToken({ aud: 'reports-service', realm_access: { roles } }), profile: { sub: 'x' } }
  const auth = {
    user, loading: false, error: '', signingOut: false, setUser: vi.fn(), setLoading: vi.fn(), setError: vi.fn(), setSigningOut: vi.fn(),
  } as unknown as AuthContextValue
  render(<AuthContext.Provider value={auth}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></AuthContext.Provider>)
}

beforeEach(() => {
  post = base
  decisionStatus = 200
  vi.stubGlobal('scrollTo', vi.fn())
  fetchMock.mockReset().mockImplementation(async (input, init) => {
    const url = String(input)
    if (init?.method === 'POST') {
      if (decisionStatus === 200) post = { ...post, state: 'REJECTED', needsReview: false }
      return new Response(JSON.stringify(post), { status: decisionStatus })
    }
    if (url.endsWith('/settings')) return new Response('{"autoPublish":false,"allowed":false}')
    return new Response(JSON.stringify(url.includes('?') ? [post] : post))
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('external post moderation', () => {
  it.each(['USER', 'ORGANIZATION'])('never asks for candidates with the role %s', async (role) => {
    show(`/admin/external-posts/${POST}`, [role])
    expect(await screen.findByText(/solo para administradores/)).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('lists what needs a person and says that nothing is published by itself', async () => {
    show('/admin/external-posts')
    expect(await screen.findByText(/publicación automática está desactivada/)).toBeTruthy()
    expect(await screen.findByText('Perdido · Perro en La Carolina')).toBeTruthy()
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('needsReview=true&page=0'))).toBe(true)
    fireEvent.change(screen.getByLabelText('Mostrar'), { target: { value: 'REJECTED' } })
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes('state=REJECTED&page=0'))).toBe(true))
  })

  it('rejects a candidate with the revision that was read and a reason', async () => {
    show(`/admin/external-posts/${POST}`)
    fireEvent.click(await screen.findByLabelText('Rechazar'))
    const button = screen.getByRole('button', { name: 'Rechazar' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), { target: { value: 'No es una mascota' } })
    fireEvent.click(button)
    expect(await screen.findByText('Decisión guardada: rechazar.')).toBeTruthy()
    expect(sent()).toEqual([{ action: 'REJECT', revision: 3, note: 'No es una mascota' }])
    expect(await screen.findByText('Esta publicación ya no admite decisiones.')).toBeTruthy()
  })

  it('publishes with explicit unknown values and refuses an erased place', async () => {
    show(`/admin/external-posts/${POST}`)
    fireEvent.click(await screen.findByLabelText('Publicar como reporte'))
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), { target: { value: 'Correcto' } })
    fireEvent.click(screen.getByRole('button', { name: 'Borrar lugar' }))
    fireEvent.click(screen.getByRole('button', { name: 'Publicar como reporte' }))
    expect(await screen.findByText(/Marca el lugar corregido/)).toBeTruthy()
    expect(sent()).toEqual([])
    cleanup()
    show(`/admin/external-posts/${POST}`)
    fireEvent.click(await screen.findByLabelText('Publicar como reporte'))
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), { target: { value: 'Correcto' } })
    fireEvent.click(screen.getByRole('button', { name: 'Publicar como reporte' }))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0]).toMatchObject({ action: 'PUBLISH', changes: {
      type: 'LOST', species: 'DOG', sex: 'UNKNOWN', size: 'No especificado', colors: ['No especificado'], locality: 'La Carolina', latitude: -0.18,
    } })
  })

  it('shows a withdrawn post, whose proposal the service erased', async () => {
    const { proposal: _erased, ...rest } = base
    post = { ...rest, state: 'WITHDRAWN', needsReview: false, sources: [], matches: [], reasons: [] }
    show(`/admin/external-posts/${POST}`)
    expect(await screen.findByText('Esta publicación ya no admite decisiones.')).toBeTruthy()
    expect(screen.queryByText('Lo que se extrajo')).toBeNull()
  })

  it('needs the report that receives the source and explains a conflict', async () => {
    decisionStatus = 409
    show(`/admin/external-posts/${POST}`)
    fireEvent.click(await screen.findByLabelText('Añadir como fuente de un reporte'))
    fireEvent.change(screen.getByLabelText('Motivo de la decisión'), { target: { value: 'Mismo caso' } })
    const reference = screen.getByLabelText('Reporte de HuellaMap')
    fireEvent.change(reference, { target: { value: 'otra cosa' } })
    fireEvent.click(screen.getByRole('button', { name: 'Añadir como fuente de un reporte' }))
    expect(await screen.findByText(/Escribe la dirección o el código/)).toBeTruthy()
    fireEvent.change(reference, { target: { value: `https://huellamap.example/reports/${REPORT}?x=1` } })
    fireEvent.click(screen.getByRole('button', { name: 'Añadir como fuente de un reporte' }))
    expect(await screen.findByText(/debe existir, estar activo y ser del mismo tipo/)).toBeTruthy()
    expect(sent()[0]).toMatchObject({ action: 'ADD_SOURCE', reportId: REPORT })
  })

  it('links only to HTTPS sources and explains matches in Spanish', async () => {
    show(`/admin/external-posts/${POST}`)
    expect((await screen.findByRole('link', { name: /Ver en Facebook/ })).getAttribute('rel')).toContain('noopener')
    expect(document.querySelector('a[href^="javascript"]')).toBeNull()
    expect(screen.getByText('No coincide: tamaño')).toBeTruthy()
  })
})

describe('moderation rules', () => {
  it('offers only what the service accepts in each state', () => {
    expect(actionsFor('PENDING')).toContain('REJECT')
    expect(actionsFor('PUBLISHED')).toEqual(['KEEP', 'LINK', 'WITHDRAW'])
    expect(actionsFor('REJECTED')).toEqual([])
    expect(actionsFor('WITHDRAWN')).toEqual([])
  })

  it('reads identifiers, and groups the codes of the pipeline', () => {
    expect(readReportId(` ${REPORT} `)).toBe(REPORT)
    expect(readReportId(`https://x.example/map/${REPORT}`)).toBeNull()
    expect(reasonTexts(base.reasons)).toEqual(['Puede repetir otro caso', 'La extracción automática tuvo dudas'])
  })
})
