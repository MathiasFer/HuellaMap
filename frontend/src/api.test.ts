import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  analyzeImage,
  createReport,
  getReport,
  listReports,
  REPORTS_PAGE_SIZE,
  reportTypeLabel,
  speciesLabel,
  type ReportPayload,
} from './api'
import { getAccessToken } from './auth'

vi.mock('./auth', () => ({ getAccessToken: vi.fn() }))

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
      species: 'DOG',
      ageRange: 'Adult',
      size: 'Medium',
      sex: 'MALE',
      colors: ['brown'],
      description: 'Brown dog',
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

  it('preserves HTTP 404 status for a missing public report', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Report not found' }), { status: 404 }))

    await expect(getReport('missing-report')).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
    })
  })

  it('requests a public reports page without an access token', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }))

    await listReports(2)

    const [url, init] = fetchCall()
    expect(url).toBe(`/api/reports?page=2&size=${REPORTS_PAGE_SIZE}`)
    expect(new Headers(init.headers).get('Authorization')).toBeNull()
  })
})
