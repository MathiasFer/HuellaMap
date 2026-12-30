import { getAccessToken, getOptionalAccessToken } from './auth'
import { apiUrl, serviceUrl } from './apiBase'

export { apiUrl, serviceUrl } from './apiBase'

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
  breed?: string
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
  /** Only in the detail of a report with external sources. */
  origin?: ReportOrigin
}

export interface ReportOrigin {
  /** True when the report comes from an external post: approximate place and contact in the original. */
  external: boolean
  sources: { platform: string; url: string; name?: string; publishedAt: string }[]
}

export interface PrivateReport {
  id: string
  type: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  breed?: string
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
  breed?: string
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

export interface SearchReportItem {
  id: string
  type: ReportType
  species: Species
  sex: Sex
  size: string
  ageRange: string
  breed?: string | null
  colors: string[]
  description: string
  locality?: string | null
  latitude?: number | null
  longitude?: number | null
  status: ReportStatus
  validUntil: string
  createdAt: string
  updatedAt: string
  images: PublicReportImage[]
  distanceMeters?: number | null
}

export interface SearchPage {
  items: SearchReportItem[]
  page: number
  size: number
  totalElements: number
  totalPages: number
  sort: 'RELEVANCE' | 'NEWEST' | 'OLDEST' | 'EXPIRING_SOON' | 'DISTANCE'
}

export interface MapBounds {
  west: number
  south: number
  east: number
  north: number
}

export interface MapPin {
  id: string
  type: ReportType
  species: Species
  locality?: string
  publishedAt: string
}

/** One location when `bounds` is absent (then `reports` lists it, up to 20); otherwise a cluster. */
export interface MapGroup {
  latitude: number
  longitude: number
  count: number
  bounds?: MapBounds
  reports: MapPin[]
}

export interface MapReports {
  total: number
  groups: MapGroup[]
}

export interface MapArea {
  locality?: string
  count: number
  bounds: MapBounds
}

export interface MapDensity {
  minimumReports: number
  /** Some cells were left out because they have fewer reports than the minimum. */
  withheld: boolean
  cells: { bounds: MapBounds; count: number }[]
  topAreas: MapArea[]
}

export interface ImageAnalysis {
  animalPresent: boolean
  species: Species | 'UNKNOWN'
  ageRange: string | null
  breed: string | null
  size: string | null
  sex: 'UNKNOWN'
  colors: string[]
  description: string | null
  confidence: number
  humanReviewRequired: true
}

/**
 * A successful status whose body is not the expected JSON. Behind a host whose SPA fallback answers
 * unknown paths with index.html (QA today for /api/search and /api/analytics), this means the
 * route is not deployed there.
 */
export const UNREADABLE_RESPONSE_CODE = 'UNREADABLE_RESPONSE'

/** Whether an error means the route is not served by an API on this origin. */
export function isRouteUnavailable(cause: unknown): boolean {
  return cause instanceof ApiError
    && (cause.status === 404 || (cause.status >= 200 && cause.status < 300 && cause.code === UNREADABLE_RESPONSE_CODE))
}

export class ApiError extends Error {
  readonly status: number
  readonly code?: string

  constructor(status: number, message: string, code?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

type AuthMode = 'none' | 'required' | 'optional'

const NETWORK_ERROR_MESSAGE =
  'No pudimos conectar con HuellaMap. Revisa tu conexión e inténtalo nuevamente.'

function messageForStatus(status: number): string {
  if (status === 400) return 'Revisa los datos del reporte e inténtalo nuevamente.'
  if (status === 401) return 'Tu sesión expiró. Inicia sesión nuevamente para continuar.'
  if (status === 403) return 'No tienes permiso para realizar esta acción.'
  if (status === 404) return 'No encontramos lo que buscabas.'
  if (status === 409) return 'El reporte cambió mientras lo actualizabas. Actualiza la página e inténtalo nuevamente.'
  if (status === 413) return 'La fotografía es demasiado grande.'
  if (status === 415) return 'El formato de la fotografía no es compatible.'
  if (status === 429) return 'Demasiadas solicitudes. Espera un momento e inténtalo nuevamente.'
  if (status === 502 || status === 503 || status === 504) {
    return 'El servicio no está disponible en este momento. Inténtalo nuevamente.'
  }
  if (status >= 500) return 'Ocurrió un problema en HuellaMap. Inténtalo nuevamente.'
  return 'No se pudo completar la solicitud. Revisa los datos e inténtalo nuevamente.'
}

async function readApiError(response: Response): Promise<ApiError> {
  let code: string | undefined
  try {
    const problem = await response.json() as { code?: unknown }
    if (typeof problem.code === 'string') code = problem.code
  } catch {
    // Error bodies are not required to be JSON, and technical details are never shown to users.
  }
  return new ApiError(response.status, messageForStatus(response.status), code)
}

async function fetchResponse(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(typeof input === 'string' ? apiUrl(input) : input, init)
  } catch (cause) {
    if (cause instanceof Error && cause.name === 'AbortError') throw cause
    throw new ApiError(0, NETWORK_ERROR_MESSAGE)
  }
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

export async function request<T>(path: string, init: RequestInit = {}, authMode: AuthMode = 'none'): Promise<T> {
  const headers = await authorizedHeaders(init.headers, authMode)
  let response = await fetchResponse(path, { ...init, headers })
  if (authMode === 'optional' && headers.has('Authorization') && response.status === 401) {
    // The token may expire after the local session check or be rejected by the server.
    const publicHeaders = new Headers(headers)
    publicHeaders.delete('Authorization')
    response = await fetchResponse(path, { ...init, headers: publicHeaders })
  }
  if (!response.ok) {
    throw await readApiError(response)
  }
  if (response.status === 204) return undefined as T
  try {
    return (await response.json()) as T
  } catch {
    throw new ApiError(response.status, 'No pudimos leer la respuesta de HuellaMap. Inténtalo nuevamente.', UNREADABLE_RESPONSE_CODE)
  }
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

export type AnalyticsGranularity = 'DAY' | 'WEEK' | 'MONTH'

/** Filters the figures were computed with, as returned by Analytics Service. */
export interface AnalyticsAppliedFilters {
  from: string
  to: string
  timeZone?: string | null
  type?: string | null
  species?: string | null
  locality?: string | null
}

export interface AnalyticsPrivacy {
  suppressed: boolean
  minimumGroupSize: number
  withheldValues?: number | null
}

export interface AnalyticsDataStatus {
  complete: boolean
  historyFromBeginning: boolean
  currentIntegrity: boolean
  openQuarantine?: number | null
  minimalDataReports?: number | null
  warnings?: string[] | null
}

/** A null count was withheld for privacy; it is never zero. */
export type WithheldCount = number | null

export interface AnalyticsSummary {
  totalReports: WithheldCount
  status?: {
    active: WithheldCount
    expiredWithoutClosure: WithheldCount
    validityUnknown: WithheldCount
    closed: WithheldCount
  } | null
  closuresByReason?: Record<string, WithheldCount> | null
  removedByModeration: WithheldCount
  declaredResolution?: { count: WithheldCount; rate?: number | null } | null
  resolutionTime?: {
    sampleSize: WithheldCount
    resolutionsWithoutTime: WithheldCount
    minimumSample: number
    medianHours?: number | null
    p90Hours?: number | null
  } | null
  dataQuality?: {
    fullDataReports?: number | null
    minimalDataReports?: number | null
    unclassifiedReports?: number | null
    openQuarantine?: number | null
    historyFromBeginning?: boolean
    currentIntegrity?: boolean
    lastEventProcessedAt?: string | null
  } | null
}

export interface AnalyticsBucket {
  key: string
  count: WithheldCount
  percentage?: number | null
}

export interface AnalyticsDistribution {
  dimension: string
  total: WithheldCount
  buckets: AnalyticsBucket[]
}

export interface AnalyticsTrendPoint {
  periodStart: string
  created: WithheldCount
  declaredResolutions: WithheldCount
}

export interface AnalyticsTrend {
  granularity: AnalyticsGranularity
  points: AnalyticsTrendPoint[]
  resolutionsWithoutTime?: WithheldCount
}

export interface AnalyticsDashboardData {
  summary: AnalyticsSummary
  distributions: AnalyticsDistribution[]
  trend: AnalyticsTrend
}

export interface AnalyticsDashboard {
  notice: string
  filters: AnalyticsAppliedFilters
  generatedAt: string
  privacy: AnalyticsPrivacy
  dataStatus: AnalyticsDataStatus
  /** Null when privacy.suppressed is true. */
  data: AnalyticsDashboardData | null
}

export const UNREADABLE_RESPONSE = 'No pudimos leer la respuesta de HuellaMap. Inténtalo nuevamente.'

/**
 * Report indicators for every signed-in account. The service authorizes every request; the
 * caller's role check only decides what the interface offers.
 */
export async function getAnalyticsDashboard(query: URLSearchParams, signal?: AbortSignal): Promise<AnalyticsDashboard> {
  const url = serviceUrl(
    import.meta.env.VITE_ANALYTICS_API_BASE_URL,
    `/api/analytics/reports/dashboard?${query.toString()}`,
  )
  const dashboard = await request<AnalyticsDashboard>(url, { signal }, 'required')
  if (!dashboard || typeof dashboard !== 'object' || !dashboard.privacy || !dashboard.dataStatus || !dashboard.filters) {
    throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  }
  if (!dashboard.privacy.suppressed && (!dashboard.data || !dashboard.data.summary || !dashboard.data.trend)) {
    throw new ApiError(200, UNREADABLE_RESPONSE)
  }
  return dashboard
}

/**
 * Public search over published reports. No bearer token is sent: the route is anonymous and a
 * supplied token would be validated against the search-service audience, which the web session
 * token does not need to carry.
 */
export async function searchReports(query: URLSearchParams, signal?: AbortSignal): Promise<SearchPage> {
  const url = serviceUrl(import.meta.env.VITE_SEARCH_API_BASE_URL, `/api/search/reports?${query.toString()}`)
  const page = await request<SearchPage>(url, { signal }, 'none')
  if (!page || !Array.isArray(page.items)) {
    throw new ApiError(200, 'No pudimos leer la respuesta de HuellaMap. Inténtalo nuevamente.', UNREADABLE_RESPONSE_CODE)
  }
  return page
}

function mapRequest<T>(path: string, query: URLSearchParams, signal?: AbortSignal): Promise<T> {
  return request<T>(serviceUrl(import.meta.env.VITE_MAP_API_BASE_URL, `/api/map/${path}?${query.toString()}`), { signal }, 'none')
}

/** Active reports of a viewport, public like Search: no bearer token is sent. */
export async function getMapReports(query: URLSearchParams, signal?: AbortSignal): Promise<MapReports> {
  const reports = await mapRequest<MapReports>('reports', query, signal)
  if (!reports || !Array.isArray(reports.groups)) throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  return reports
}

export async function getMapDensity(query: URLSearchParams, signal?: AbortSignal): Promise<MapDensity> {
  const density = await mapRequest<MapDensity>('density', query, signal)
  if (!density || !Array.isArray(density.cells) || !Array.isArray(density.topAreas)) {
    throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  }
  return density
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

/** Body of a file that needs the session of the caller, for example a CSV. */
export async function fetchPrivateFile(url: string, signal?: AbortSignal): Promise<Blob> {
  const response = await fetchResponse(url, { headers: await authorizedHeaders(undefined, 'required'), signal, cache: 'no-store' })
  if (!response.ok) throw await readApiError(response)
  // The SPA fallback of a host without this route would otherwise be saved as the file.
  if ((response.headers.get('Content-Type') ?? '').includes('text/html')) {
    throw new ApiError(response.status, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  }
  return response.blob()
}

export async function fetchPrivateImage(
  reportId: string,
  imageId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const headers = await authorizedHeaders(undefined, 'required')
  const response = await fetchResponse(
    `/api/reports/${encodeURIComponent(reportId)}/images/${encodeURIComponent(imageId)}`,
    { headers, signal, cache: 'no-store' },
  )
  if (!response.ok) {
    throw await readApiError(response)
  }
  try {
    return await response.blob()
  } catch {
    throw new ApiError(response.status, 'No pudimos cargar la fotografía. Inténtalo nuevamente.')
  }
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
