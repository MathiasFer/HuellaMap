import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  analyzeImage,
  createReport,
  fetchPrivateImage,
  getPublicDisplayImages,
  getPublicImageUrl,
  getReport,
  listReports,
  REPORTS_PAGE_SIZE,
  reportTypeLabel,
  speciesLabel,
  type PrivateReport,
  type PublicReport,
  type ReportPayload,
} from './api'
import { getAccessToken, getOptionalAccessToken } from './auth'

vi.mock('./auth', () => ({
  getAccessToken: vi.fn(),
  getOptionalAccessToken: vi.fn(),
}))

const fetchMock = vi.fn<typeof fetch>()

function fetchCall(): [RequestInfo | URL, RequestInit] {
  const call = fetchMock.mock.calls[0]
  if (!call || !call[1]) throw new Error('Expected an API request with request options.')
  return [call[0], call[1]]
}

beforeEach(() => {
  fetchMock.mockReset()
  fetchMock.mockResolvedValue(new Response(JSON.stringify({ id: 'report-id' }), { status: 201 }))
  vi.stubGlobal('fetch', fetchMock)
  vi.mocked(getAccessToken).mockResolvedValue('test-access-token')
  vi.mocked(getOptionalAccessToken).mockResolvedValue(null)
})

describe('backend report contract', () => {
  it('uses only report type enum values supported by Reports Service', () => {
    const supported: ReportPayload['type'][] = ['LOST', 'SIGHTED', 'FOUND', 'ADOPTION']
    expect(supported.map((type) => reportTypeLabel(type!))).toEqual([
      'Perdido',
      'Avistado',
      'Encontrado',
      'En adopción',
    ])
  })

  it('requires manual species selection when image analysis cannot identify a species', () => {
    expect(speciesLabel('UNKNOWN')).toBe('Sin identificar')
  })

  it('sends report JSON and the selected image as authenticated multipart parts', async () => {
    const report: ReportPayload = {
      type: 'FOUND',
      species: 'CAT',
      sex: 'UNKNOWN',
      size: 'Small',
      ageRange: 'Adult',
      colors: ['black'],
      description: 'Cat near the park',
      validUntil: '2030-01-01T00:00:00Z',
      locality: null,
    }
    const image = new File(['image'], 'cat.png', { type: 'image/png' })

    await createReport(report, image)

    const [url, init] = fetchCall()
    expect(url).toBe('/api/reports')
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer test-access-token')
    expect(new Headers(init.headers).get('Content-Type')).toBeNull()
    const form = init.body as FormData
    expect(JSON.parse(await (form.get('report') as Blob).text())).toEqual(report)
    const uploadedImage = form.get('image') as File
    expect(uploadedImage.name).toBe(image.name)
    expect(uploadedImage.type).toBe(image.type)
  })

  it('uploads the actual image to the authenticated analysis endpoint', async () => {
    const image = new File(['image'], 'pet.png', { type: 'image/png' })
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      animalPresent: true,
      species: 'DOG',
      ageRange: null,
      breed: null,
      size: 'Mediano',
      sex: 'MALE',
      colors: ['brown'],
      description: 'Perro de pelaje café',
      confidence: 0.9,
      humanReviewRequired: false,
    }), { status: 200 }))

    const result = await analyzeImage(image)

    const [url, init] = fetchCall()
    expect(url).toBe('/api/reports/analyze-image')
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer test-access-token')
    const uploadedImage = (init.body as FormData).get('image') as File
    expect(uploadedImage.name).toBe(image.name)
    expect(result.species).toBe('DOG')
  })

  it('preserves HTTP 404 status without exposing raw backend error details', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      detail: 'Report not found',
      code: 'REPORT_NOT_FOUND',
    }), { status: 404 }))

    await expect(getReport('missing-report')).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      code: 'REPORT_NOT_FOUND',
      message: 'No encontramos lo que buscabas.',
    })
  })

  it('maps server failures to a Spanish message without technical details', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      detail: 'Internal failure in ReportService at line 42',
    }), { status: 500 }))

    await expect(getReport('server-error')).rejects.toMatchObject({
      name: 'ApiError',
      status: 500,
      message: 'Ocurrió un problema en HuellaMap. Inténtalo nuevamente.',
    })
  })

  it('maps network failures to a Spanish connection message', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await expect(listReports()).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
      message: 'No pudimos conectar con HuellaMap. Revisa tu conexión e inténtalo nuevamente.',
    })
  })

  it('requests a public reports page without an access token', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }))

    await listReports(2)

    const [url, init] = fetchCall()
    expect(url).toBe(`/api/reports?page=2&size=${REPORTS_PAGE_SIZE}`)
    expect(new Headers(init.headers).get('Authorization')).toBeNull()
  })

  it('requests a public photo signed URL without an access token or query parameters', async () => {
    const signedUrl = 'http://127.0.0.1:8333/huellamap-reports/report-images/img-1?X-Amz-Signature=abc'
    const expiresAt = '2030-01-01T00:15:00Z'
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ url: signedUrl, expiresAt }), { status: 200 }),
    )

    const result = await getPublicImageUrl('report-1', 'img-1')

    const [url, init] = fetchCall()
    expect(url).toBe('/api/reports/report-1/images/img-1/public-url')
    expect(init.cache).toBe('no-store')
    expect(new Headers(init.headers).get('Authorization')).toBeNull()
    expect(result).toEqual({ url: signedUrl, expiresAt })
  })

  it('requests private report images with an authenticated bearer token', async () => {
    fetchMock.mockResolvedValueOnce(new Response('png-bytes', { status: 200, headers: { 'Content-Type': 'image/png' } }))

    const blob = await fetchPrivateImage('report-1', 'img-private')

    const [url, init] = fetchCall()
    expect(url).toBe('/api/reports/report-1/images/img-private')
    expect(init.cache).toBe('no-store')
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer test-access-token')
    expect(await blob.text()).toBe('png-bytes')
  })

  it('requests report details anonymously when signed out and with token when signed in', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ id: 'r1' }), { status: 200 }))
    await getReport('r1')
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization')).toBeNull()

    vi.mocked(getOptionalAccessToken).mockResolvedValueOnce('optional-token')
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ id: 'r2' }), { status: 200 }))
    await getReport('r2')
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get('Authorization')).toBe('Bearer optional-token')
  })

  it('retries a rejected optional bearer once without credentials for public details', async () => {
    vi.mocked(getOptionalAccessToken).mockResolvedValueOnce('rejected-token')
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }))
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ id: 'public-report' })))

    await expect(getReport('public-report')).resolves.toMatchObject({ id: 'public-report' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization')).toBe('Bearer rejected-token')
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get('Authorization')).toBeNull()
  })

  it('preserves restricted report denial when the optional bearer is rejected', async () => {
    vi.mocked(getOptionalAccessToken).mockResolvedValueOnce('rejected-token')
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }))
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 403 }))

    await expect(getReport('restricted-report')).rejects.toMatchObject({ status: 403 })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('filters eligible public images according to publication consent, status, and expiration', () => {
    const publicReport: PublicReport = {
      id: 'pub-1',
      type: 'LOST',
      species: 'DOG',
      sex: 'MALE',
      size: 'Mediano',
      ageRange: 'Adulto',
      colors: ['café'],
      description: 'Perro perdido',
      status: 'PUBLISHED',
      validUntil: '2035-01-01T00:00:00Z',
      createdAt: '2026-01-01T00:00:00Z',
      updatedAt: '2026-01-01T00:00:00Z',
      images: [{ id: 'img-public', contentType: 'image/png' }],
    }
    expect(getPublicDisplayImages(publicReport)).toEqual([{ id: 'img-public', contentType: 'image/png' }])

    const privateReport: PrivateReport = {
      ...publicReport,
      id: 'priv-1',
      publisherId: 'owner-1',
      images: [
        { id: 'img-private', contentType: 'image/png', sizeBytes: 100, createdAt: '2026-01-01T00:00:00Z', publicDisplay: false },
        { id: 'img-consented', contentType: 'image/png', sizeBytes: 100, createdAt: '2026-01-01T00:00:00Z', publicDisplay: true },
      ],
    }
    expect(getPublicDisplayImages(privateReport).map((item) => item.id)).toEqual(['img-consented'])

    expect(getPublicDisplayImages({ ...privateReport, status: 'CLOSED' })).toEqual([])
    expect(getPublicDisplayImages({ ...publicReport, validUntil: '2020-01-01T00:00:00Z' })).toEqual([])
  })
})
