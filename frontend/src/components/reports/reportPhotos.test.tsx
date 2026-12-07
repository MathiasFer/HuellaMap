import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderToString } from 'react-dom/server'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { PrivateReport, PublicReport } from '../../api'
import * as api from '../../api'
import { AuthContext, type AuthContextValue } from '../../auth/AuthContext'
import ReportDetailPage from '../../pages/ReportDetailPage'
import ReportList from './ReportList'
import ReportPhotoGallery from './ReportPhotoGallery'
import { ReportEditor } from './ReportForms'
import {
  buildCreateReportPayload,
  PHOTO_PUBLICATION_CONSENT_LABEL,
} from './reportFormState'

vi.mock('../../auth', () => ({
  getAccessToken: vi.fn().mockResolvedValue('token'),
  getOptionalAccessToken: vi.fn().mockResolvedValue(null),
  userManager: {
    events: { addUserLoaded: vi.fn(), addUserUnloaded: vi.fn(), removeUserLoaded: vi.fn(), removeUserUnloaded: vi.fn() },
    getUser: vi.fn(),
  },
}))

const publicReportWithPhoto: PublicReport = {
  id: 'report-public-photo',
  type: 'LOST',
  species: 'DOG',
  sex: 'MALE',
  size: 'Mediano',
  ageRange: 'Adulto',
  colors: ['café'],
  description: 'Perro con collar azul.',
  locality: 'La Floresta',
  status: 'PUBLISHED',
  validUntil: '2035-01-01T00:00:00Z',
  createdAt: '2026-12-01T00:00:00Z',
  updatedAt: '2026-12-01T00:00:00Z',
  images: [{ id: 'img-public-1', contentType: 'image/jpeg' }],
}

const privateOnlyReport: PrivateReport = {
  ...publicReportWithPhoto,
  id: 'report-private-photo',
  publisherId: 'owner-sub',
  images: [{
    id: 'img-private-1',
    contentType: 'image/png',
    sizeBytes: 1234,
    createdAt: '2026-12-01T00:00:00Z',
    publicDisplay: false,
  }],
}

describe('public photos, gallery, consent, and authorization boundaries', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders species illustration when no public image exists and omits private photos in public lists', () => {
    const markup = renderToString(
      <ReportList
        reports={[
          { ...publicReportWithPhoto, id: 'no-photo', images: [] },
          privateOnlyReport,
        ]}
        loading={false}
        onSelect={() => undefined}
      />,
    )

    expect(markup).toContain('card-illustration animal-dog')
    expect(markup).not.toContain('Foto privada')
  })

  it('shows owner image visibility badges only inside owner dashboard mode', () => {
    const markup = renderToString(
      <ReportList
        reports={[privateOnlyReport]}
        loading={false}
        imageAccess="owner"
        onSelect={() => undefined}
      />,
    )

    expect(markup).toContain('Foto privada')
  })

  it('renders neutral fallback when gallery has no public images and thumbnails for multiple images', () => {
    const emptyMarkup = renderToString(
      <ReportPhotoGallery
        reportId="r1"
        reportStatus="PUBLISHED"
        validUntil="2035-01-01T00:00:00Z"
        type="LOST"
        species="CAT"
        images={[]}
      />,
    )
    expect(emptyMarkup).toContain('Ilustración de gato sin fotografía pública')
    expect(emptyMarkup).not.toContain('privadas')

    const multiMarkup = renderToString(
      <ReportPhotoGallery
        reportId="r2"
        reportStatus="PUBLISHED"
        validUntil="2035-01-01T00:00:00Z"
        type="FOUND"
        species="DOG"
        locality="Quito"
        images={[
          { id: 'img-1', contentType: 'image/png' },
          { id: 'img-2', contentType: 'image/jpeg' },
        ]}
      />,
    )
    expect(multiMarkup).toContain('Ver fotografía 1 de 2')
    expect(multiMarkup).toContain('Ver fotografía 2 de 2')
  })

  it('keeps owner edit/close controls out of ReportDetailPage and does not inspect publisherId', () => {
    const auth: AuthContextValue = {
      user: { profile: { sub: 'owner-sub' } } as never,
      loading: false,
      error: '',
      signingOut: false,
      setUser: () => undefined,
      setLoading: () => undefined,
      setError: () => undefined,
      setSigningOut: () => undefined,
    }
    vi.spyOn(api, 'getReport').mockResolvedValue(publicReportWithPhoto)

    const markup = renderToString(
      <AuthContext.Provider value={auth}>
        <MemoryRouter initialEntries={['/reports/report-public-photo']}>
          <Routes>
            <Route path="/reports/:id" element={<ReportDetailPage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    )

    expect(markup).not.toContain('Editar reporte')
    expect(markup).not.toContain('Cerrar reporte')
    expect(markup).not.toContain('Las imágenes se mantienen privadas')
  })

  it('renders unchecked photo publication consent with public/private explanation in create form', () => {
    const markup = renderToString(
      <ReportEditor report={null} onCancel={() => undefined} onSaved={() => undefined} />,
    )

    expect(markup).toContain(PHOTO_PUBLICATION_CONSENT_LABEL)
    expect(markup).toContain('Fotografía privada (predeterminada)')
    expect(markup).toContain('Fotografía pública')
    expect(markup).toMatch(/<input type="checkbox"[^>]*disabled=""/)
    expect(markup).not.toMatch(/<input type="checkbox"[^>]*checked=""/)
  })

  it('sends publishImage: true only when an image exists and user consented', () => {
    const basePayload = {
      species: 'DOG' as const,
      sex: 'UNKNOWN' as const,
      size: 'Mediano',
      ageRange: 'Adulto',
      colors: ['café'],
      description: 'Perro amistoso',
      validUntil: '2035-01-01T00:00:00.000Z',
      locality: null,
    }
    const file = new File(['abc'], 'dog.png', { type: 'image/png' })

    expect(buildCreateReportPayload(basePayload, 'LOST', null, true).publishImage).toBe(false)
    expect(buildCreateReportPayload(basePayload, 'LOST', file, false).publishImage).toBe(false)
    expect(buildCreateReportPayload(basePayload, 'LOST', file, true).publishImage).toBe(true)
  })
})
