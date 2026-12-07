import { getAccessToken, getOptionalAccessToken } from './auth'

export type ReportType = 'LOST' | 'SIGHTED' | 'FOUND' | 'ADOPTION'
export type Species = 'DOG' | 'CAT' | 'OTHER'
export type Sex = 'MALE' | 'FEMALE' | 'UNKNOWN'
export type ReportStatus = 'PUBLISHED' | 'CLOSED' | 'REMOVED'
export type ClosureReason = 'REUNITED' | 'ADOPTED' | 'EXPIRED' | 'REMOVED'
export type OwnerClosureReason = Exclude<ClosureReason, 'REMOVED'>

export interface PublicReportImage {
  id: string
  contentType: string
}

export interface PrivateReportImage {
  id: string
  contentType: string
  sizeBytes: number
  createdAt: string
  publicDisplay: boolean
}

export type ReportImage = PublicReportImage | PrivateReportImage

export interface PublicReport {
  id: string
  type: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  colors: string[]
  description: string
  locality?: string | null
  latitude?: number | null
  longitude?: number | null
  status: 'PUBLISHED'
  validUntil: string
  createdAt: string
  updatedAt: string
  images: PublicReportImage[]
}

export interface PrivateReport {
  id: string
  type: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  colors: string[]
  description: string
  locality?: string | null
  latitude?: number | null
  longitude?: number | null
  status: ReportStatus
  validUntil: string
  createdAt: string
  updatedAt: string
  publisherId: string
  locationAccuracyMeters?: number | null
  closureReason?: ClosureReason | null
  images: PrivateReportImage[]
}

export type Report = PublicReport | PrivateReport

export interface PublicPhotoAccess {
  url: string
  expiresAt: string
}

export interface ReportPayload {
  type?: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  colors: string[]
  description: string
  latitude?: number | null
  longitude?: number | null
  locationAccuracyMeters?: number | null
  validUntil?: string
  locality?: string | null
  clearCoordinates?: boolean
  publishImage?: boolean
}

export const REPORTS_PAGE_SIZE = 20

export interface ImageAnalysis {
  species: string
  ageRange: string
  size: string
  sex: string
  colors: string[]
  description: string
  confidence: number
  humanReviewRequired: boolean
}

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

type AuthMode = 'none' | 'required' | 'optional'

async function readApiError(response: Response): Promise<ApiError> {
  const body = await response.text()
  let message = body || `Error HTTP ${response.status}`
  try {
    const problem = JSON.parse(body) as { detail?: string; message?: string }
    message = problem.detail || problem.message || message
  } catch {
    // The service may return a plain-text error.
  }
  return new ApiError(response.status, message)
}

async function authorizedHeaders(initHeaders: HeadersInit | undefined, authMode: AuthMode): Promise<Headers> {
  const headers = new Headers(initHeaders)
  if (authMode === 'required') {
    headers.set('Authorization', `Bearer ${await getAccessToken()}`)
  } else if (authMode === 'optional') {
    const token = await getOptionalAccessToken()
    if (token) {
      headers.set('Authorization', `Bearer ${token}`)
    }
  }
  return headers
}

async function request<T>(path: string, init: RequestInit = {}, authMode: AuthMode = 'none'): Promise<T> {
  const headers = await authorizedHeaders(init.headers, authMode)
  let response = await fetch(path, { ...init, headers })
  if (authMode === 'optional' && headers.has('Authorization') && response.status === 401) {
    // The token may expire after the local session check or be rejected by the server.
    const publicHeaders = new Headers(headers)
    publicHeaders.delete('Authorization')
    response = await fetch(path, { ...init, headers: publicHeaders })
  }
  if (!response.ok) {
    throw await readApiError(response)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export function isPrivateReportImage(image: ReportImage): image is PrivateReportImage {
  return 'publicDisplay' in image
}

export function getPublicDisplayImages(report: Report): PublicReportImage[] {
  if (report.status !== 'PUBLISHED') return []
  const validUntilMs = Date.parse(report.validUntil)
  if (Number.isFinite(validUntilMs) && validUntilMs <= Date.now()) return []
  return report.images.filter((image) => !isPrivateReportImage(image) || image.publicDisplay)
}

export function listReports(page = 0): Promise<PublicReport[]> {
  return request(`/api/reports?page=${page}&size=${REPORTS_PAGE_SIZE}`)
}

export function listMyReports(page = 0): Promise<PrivateReport[]> {
  return request(`/api/reports/mine?page=${page}&size=20`, {}, 'required')
}

export function getReport(id: string, signal?: AbortSignal): Promise<Report> {
  return request(`/api/reports/${encodeURIComponent(id)}`, { signal }, 'optional')
}

export function getPublicImageUrl(
  reportId: string,
  imageId: string,
  signal?: AbortSignal,
): Promise<PublicPhotoAccess> {
  return request(
    `/api/reports/${encodeURIComponent(reportId)}/images/${encodeURIComponent(imageId)}/public-url`,
    { signal, cache: 'no-store' },
    'none',
  )
}

export async function fetchPrivateImage(
  reportId: string,
  imageId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const headers = await authorizedHeaders(undefined, 'required')
  const response = await fetch(
    `/api/reports/${encodeURIComponent(reportId)}/images/${encodeURIComponent(imageId)}`,
    { headers, signal, cache: 'no-store' },
  )
  if (!response.ok) {
    throw await readApiError(response)
  }
  return response.blob()
}

export function analyzeImage(file: File, signal?: AbortSignal): Promise<ImageAnalysis> {
  const data = new FormData()
  data.append('image', file, file.name)
  return request('/api/reports/analyze-image', { method: 'POST', body: data, signal }, 'required')
}

export function createReport(payload: ReportPayload, image?: File): Promise<PrivateReport> {
  const data = new FormData()
  data.append('report', new Blob([JSON.stringify(payload)], { type: 'application/json' }))
  if (image) data.append('image', image, image.name)
  return request('/api/reports', { method: 'POST', body: data }, 'required')
}

export function updateReport(id: string, payload: Partial<ReportPayload>): Promise<PrivateReport> {
  return request(
    `/api/reports/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    'required',
  )
}

export function closeReport(id: string, reason: ClosureReason, note: string): Promise<PrivateReport> {
  return request(
    `/api/reports/${encodeURIComponent(id)}/close`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, note: note || null }),
    },
    'required',
  )
}

export function reportTypeLabel(type: ReportType): string {
  if (type === 'LOST') return 'Perdido'
  if (type === 'SIGHTED') return 'Avistado'
  if (type === 'FOUND') return 'Encontrado'
  if (type === 'ADOPTION') return 'En adopción'
  return type
}

export function speciesLabel(species: Species | 'UNKNOWN'): string {
  if (species === 'DOG') return 'Perro'
  if (species === 'CAT') return 'Gato'
  if (species === 'OTHER') return 'Otro'
  return 'Sin identificar'
}
