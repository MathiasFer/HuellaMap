import { getAccessToken } from './auth'

export type ReportType = 'LOST' | 'SIGHTED' | 'FOUND' | 'ADOPTION'
export type Species = 'DOG' | 'CAT' | 'OTHER'
export type Sex = 'MALE' | 'FEMALE' | 'UNKNOWN'
export type ClosureReason = 'REUNITED' | 'ADOPTED' | 'EXPIRED'

export interface ReportImage {
  id: string
  contentType: string
  sizeBytes: number
  createdAt: string
}

export interface Report {
  id: string
  type: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  colors: string[]
  description: string
  latitude: number | null
  longitude: number | null
  locationAccuracyMeters: number | null
  locality: string | null
  status: 'PUBLISHED' | 'CLOSED' | 'REMOVED'
  closureReason: string | null
  validUntil: string
  createdAt: string
  updatedAt: string
  publisherId: string | null
  images: ReportImage[]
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
  validUntil: string
  locality?: string | null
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

async function request<T>(path: string, init: RequestInit = {}, authenticated = false): Promise<T> {
  const headers = new Headers(init.headers)
  if (authenticated) {
    headers.set('Authorization', `Bearer ${await getAccessToken()}`)
  }
  const response = await fetch(path, { ...init, headers })
  if (!response.ok) {
    const body = await response.text()
    let message = body || `Error HTTP ${response.status}`
    try {
      const problem = JSON.parse(body) as { detail?: string; message?: string }
      message = problem.detail || problem.message || message
    } catch {
      // The service may return a plain-text error.
    }
    throw new ApiError(response.status, message)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export function listReports(page = 0): Promise<Report[]> {
  return request(`/api/reports?page=${page}&size=${REPORTS_PAGE_SIZE}`)
}

export function listMyReports(page = 0): Promise<Report[]> {
  return request(`/api/reports/mine?page=${page}&size=20`, {}, true)
}

export function getReport(id: string): Promise<Report> {
  return request(`/api/reports/${encodeURIComponent(id)}`)
}

export function analyzeImage(file: File, signal?: AbortSignal): Promise<ImageAnalysis> {
  const data = new FormData()
  data.append('image', file, file.name)
  return request('/api/reports/analyze-image', { method: 'POST', body: data, signal }, true)
}

export function createReport(payload: ReportPayload, image?: File): Promise<Report> {
  const data = new FormData()
  data.append('report', new Blob([JSON.stringify(payload)], { type: 'application/json' }))
  if (image) data.append('image', image, image.name)
  return request('/api/reports', { method: 'POST', body: data }, true)
}

export function updateReport(id: string, payload: Partial<ReportPayload>): Promise<Report> {
  return request(
    `/api/reports/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    true,
  )
}

export function closeReport(id: string, reason: ClosureReason, note: string): Promise<Report> {
  return request(
    `/api/reports/${encodeURIComponent(id)}/close`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, note: note || null }),
    },
    true,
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
