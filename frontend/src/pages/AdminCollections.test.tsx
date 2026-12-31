// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useRoutes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeToken } from '../analytics/testFixtures'
import { AuthContext, type AuthContextValue } from '../auth/AuthContext'
import type { CollectionRun, CollectionStatus } from '../moderation/collections'

vi.mock('../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue('token'),
  getAccountConsoleUrl: () => 'https://identity.example/account/',
  signIn: vi.fn(), signOut: vi.fn(),
}))

import { appRoutes } from '../appRoutes'

const run: CollectionRun = {
  runId: '70000000-0000-4000-8000-000000000001', state: 'FAILED', reason: 'SESSION_EXPIRED', requestedAt: '2026-12-29T12:00:00Z',
  startedAt: '2026-12-29T12:00:01Z', finishedAt: '2026-12-29T12:05:00Z', sourcesTotal: 3, sourcesDone: 1, postsFound: 12, postsStored: 9, failures: 2,
}
const idle: CollectionStatus = {
  pendingEvents: 0, sources: 3, sourcesNeverRead: 0, earliestDate: '2026-12-28T05:00:00Z', windowHours: 36,
  pending: { since: '2026-12-29T10:00:00Z', until: '2026-12-30T12:00:00Z' }, missed: null, active: null, recent: [run],
}
let status: CollectionStatus
let answer: number
const fetchMock = vi.fn<typeof fetch>()
const posts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')

function App() {
  return useRoutes(appRoutes)
}

function show(roles = ['ADMIN']) {
  const user = { access_token: fakeToken({ aud: 'reports-service', realm_access: { roles } }), profile: { sub: 'x' } }
  const auth = {
    user, loading: false, error: '', signingOut: false, setUser: vi.fn(), setLoading: vi.fn(), setError: vi.fn(), setSigningOut: vi.fn(),
  } as unknown as AuthContextValue
  render(<AuthContext.Provider value={auth}><MemoryRouter initialEntries={['/admin/collections']}><App /></MemoryRouter></AuthContext.Provider>)
}

beforeEach(() => {
  status = idle
  answer = 202
  vi.stubGlobal('scrollTo', vi.fn())
  fetchMock.mockReset().mockImplementation(async (_input, init) => {
    if (init?.method !== 'POST') return new Response(JSON.stringify(status))
    const active: CollectionRun = { ...run, state: 'REQUESTED', reason: null, finishedAt: null, startedAt: null, sourcesDone: 0, sourcesTotal: 0 }
    status = { ...idle, active, recent: [active, run] }
    return new Response(answer === 202 ? JSON.stringify(active) : '{"detail":"x"}', { status: answer })
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('collections on demand', () => {
  it.each(['USER', 'ORGANIZATION'])('asks nothing with the role %s', async (role) => {
    show([role])
    expect(await screen.findByText(/solo para administradores/)).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('shows the pending interval and why the last collection failed', async () => {
    show()
    expect(await screen.findByText(/Pendiente de leer: desde .* en 3 fuentes autorizadas/)).toBeTruthy()
    expect(screen.getByText(/La sesión de la cuenta venció/)).toBeTruthy()
    expect(screen.getByText(/9 publicaciones nuevas de 12 leídas/)).toBeTruthy()
  })

  it('starts one collection and does not allow another while it is active', async () => {
    show()
    const button = await screen.findByRole<HTMLButtonElement>('button', { name: 'Recolectar publicaciones' })
    fireEvent.click(button)
    fireEvent.click(button)
    await waitFor(() => expect(screen.getAllByText('En espera').length).toBe(2))
    expect(posts()).toHaveLength(1)
    expect(String(posts()[0][0])).toContain('/api/scraper/collections')
    expect(button.disabled).toBe(true)
  })

  it('explains that another administrator was first', async () => {
    answer = 409
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Recolectar publicaciones' }))
    expect(await screen.findByText(/Ya hay una recolección en curso/)).toBeTruthy()
  })

  it('warns about what can no longer be collected, and needs an authorized source', async () => {
    status = { ...idle, sources: 0, pending: null, missed: { since: '2026-12-28T10:00:00Z', until: '2026-12-28T20:00:00Z' }, recent: [] }
    show()
    expect(await screen.findByText(/ya no se puede recolectar/)).toBeTruthy()
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Recolectar publicaciones' }).disabled).toBe(true)
  })
})
