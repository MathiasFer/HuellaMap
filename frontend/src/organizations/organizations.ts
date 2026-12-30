import {
  ApiError, fetchPrivateFile, request, serviceUrl, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE, type ReportType, type Species,
} from '../api'

export type OrganizationKind = 'SHELTER' | 'RESCUE_GROUP' | 'VETERINARY' | 'PUBLIC_ENTITY' | 'OTHER'
export type OrganizationStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'SUSPENDED'
export type MemberRole = 'OWNER' | 'MEMBER'

export interface OrganizationProfile {
  name: string
  kind: OrganizationKind
  locality: string
  website: string | null
  about: string | null
}

export interface Organization extends OrganizationProfile {
  id: string
  status: OrganizationStatus
  webhookConfigured: boolean
  createdAt: string
}

export interface Member {
  accountId: string
  role: MemberRole
  joinedAt: string
}

export interface Batch {
  id: string
  status: 'QUEUED' | 'PROCESSING' | 'COMPLETED' | 'FAILED' | 'CANCELLED'
  total: number
  created: number
  rejected: number
  pending: number
  createdAt: string
  finishedAt: string | null
}

export interface BatchRow {
  row: number
  status: 'PENDING' | 'CREATED' | 'REJECTED'
  reportId: string | null
  errors: { field: string | null; code: string }[] | null
}

export interface ExportFilters {
  types: ReportType[]
  species: Species[]
  locality: string | null
  publishedFrom: string | null
  publishedTo: string | null
}

export interface ReportExport {
  id: string
  status: 'QUEUED' | 'READY' | 'FAILED' | 'CANCELLED' | 'EXPIRED'
  filters: ExportFilters
  items: number | null
  /** There were more reports than one export admits. */
  truncated: boolean
  createdAt: string
  finishedAt: string | null
}

export type Quota = Record<'BATCHES' | 'BATCH_ROWS' | 'EXPORTS', { used: number; limit: number }>

export const PAGE_SIZE = 20

/** Refusals of the service that a person can act on. The rest keep the general message of their status. */
const MESSAGES: Record<string, string> = {
  ROLE_REQUIRED: 'Tu cuenta todavía no tiene el rol de organización. Un administrador de HuellaMap debe asignarlo.',
  NOT_A_MEMBER: 'No perteneces a esta organización.',
  OWNER_REQUIRED: 'Solo un responsable de la organización puede hacerlo.',
  ORGANIZATION_NOT_APPROVED: 'La organización no está aprobada.',
  INVITATION_INVALID: 'La invitación no existe, ya se usó o venció.',
  APPLICATION_PENDING: 'Ya tienes una solicitud pendiente.',
  NAME_TAKEN: 'Ya existe una organización con ese nombre.',
  NAME_LOCKED: 'El nombre y el tipo solo se pueden cambiar antes de la aprobación.',
  DECISION_NOT_ALLOWED: 'Otra persona ya cambió el estado de esta organización. Actualiza la lista.',
  LAST_OWNER: 'La organización necesita al menos un responsable.',
  TOO_MANY_INVITATIONS: 'Hay demasiadas invitaciones pendientes. Espera a que se usen o venzan.',
  BATCH_CONFLICT: 'Ese lote ya se envió con otro archivo.',
  DUPLICATE_FILE: 'Este archivo ya se envió en otro lote.',
  EXPORT_NOT_READY: 'La exportación todavía no está lista.',
  EXPORT_EXPIRED: 'La exportación venció. Pide otra.',
  FILE_EMPTY: 'El archivo no tiene reportes.',
  FILE_ENCODING: 'El archivo debe guardarse como CSV UTF-8.',
  FILE_FORMAT: 'El archivo no es un CSV válido.',
  FILE_HEADER: 'Las columnas no son las esperadas. Usa la plantilla y no agregues columnas.',
  FILE_TOO_MANY_ROWS: 'El archivo supera las 500 filas.',
  FILE_TOO_LARGE: 'El archivo supera los 2 MB.',
  DATE_ORDER: 'La fecha inicial no puede ser posterior a la final.',
  WEBHOOK_URL: 'La dirección debe ser HTTPS, pública y sin credenciales.',
  QUOTA_EXCEEDED: 'La organización alcanzó su límite diario. Inténtalo mañana.',
  BATCHES_UNAVAILABLE: 'La carga por lotes todavía no está disponible.',
  WEBHOOKS_UNAVAILABLE: 'Los avisos automáticos todavía no están disponibles.',
  INVALID_REQUEST: 'Revisa los datos e inténtalo nuevamente.',
}

function explained(cause: unknown): unknown {
  const message = cause instanceof ApiError && cause.code ? MESSAGES[cause.code] : undefined
  return message ? new ApiError((cause as ApiError).status, message, (cause as ApiError).code) : cause
}

const url = (path: string) => serviceUrl(import.meta.env.VITE_ORGANIZATION_API_BASE_URL, `/api/organizations${path}`)
const id = encodeURIComponent

async function send<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const form = body instanceof FormData
  try {
    return await request<T>(url(path), {
      method,
      signal,
      ...(body === undefined ? {} : form ? { body } : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    }, 'required')
  } catch (cause) {
    throw explained(cause)
  }
}

async function list<T>(path: string, signal?: AbortSignal): Promise<T[]> {
  const items = await send<T[]>(path, 'GET', undefined, signal)
  if (!Array.isArray(items)) throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  return items
}

export const myOrganizations = (signal?: AbortSignal) => list<Organization>('/mine', signal)
export const applyOrganization = (profile: OrganizationProfile) => send<Organization>('', 'POST', profile)
export const acceptInvitation = (code: string) => send<Organization>('/invitations/accept', 'POST', { code })
export const getOrganization = (organization: string, signal?: AbortSignal) =>
  send<Organization>(`/${id(organization)}`, 'GET', undefined, signal)
export const updateOrganization = (organization: string, profile: OrganizationProfile) =>
  send<Organization>(`/${id(organization)}`, 'PUT', profile)

export const listMembers = (organization: string, signal?: AbortSignal) => list<Member>(`/${id(organization)}/members`, signal)
export const changeMemberRole = (organization: string, account: string, role: MemberRole) =>
  send<void>(`/${id(organization)}/members/${id(account)}`, 'PUT', { role })
export const removeMember = (organization: string, account: string) =>
  send<void>(`/${id(organization)}/members/${id(account)}`, 'DELETE')
export const inviteMember = (organization: string) =>
  send<{ code: string; validDays: number }>(`/${id(organization)}/invitations`, 'POST')

export const getQuota = (organization: string, signal?: AbortSignal) =>
  send<Quota>(`/${id(organization)}/quota`, 'GET', undefined, signal)
export const listBatches = (organization: string, page: number, signal?: AbortSignal) =>
  list<Batch>(`/${id(organization)}/batches?page=${page}&size=${PAGE_SIZE}`, signal)
export const listRejectedRows = (organization: string, batch: string, signal?: AbortSignal) =>
  list<BatchRow>(`/${id(organization)}/batches/${id(batch)}/rows?status=REJECTED&size=500`, signal)

/** Repeating it with the same identifier and file is safe: the service never creates the reports twice. */
export function submitBatch(organization: string, batch: string, file: File): Promise<Batch> {
  const data = new FormData()
  data.append('file', file, file.name)
  return send<Batch>(`/${id(organization)}/batches/${id(batch)}`, 'PUT', data)
}

export const listExports = (organization: string, page: number, signal?: AbortSignal) =>
  list<ReportExport>(`/${id(organization)}/exports?page=${page}&size=${PAGE_SIZE}`, signal)
export const requestExport = (organization: string, filters: ExportFilters) =>
  send<ReportExport>(`/${id(organization)}/exports`, 'POST', filters)

export async function fetchExportFile(organization: string, reportExport: string): Promise<Blob> {
  try {
    return await fetchPrivateFile(url(`/${id(organization)}/exports/${id(reportExport)}/file`))
  } catch (cause) {
    throw explained(cause)
  }
}

export const saveWebhook = (organization: string, address: string) =>
  send<{ secret: string }>(`/${id(organization)}/webhook`, 'PUT', { url: address })
export const removeWebhook = (organization: string) => send<void>(`/${id(organization)}/webhook`, 'DELETE')

export const listOrganizations = (status: OrganizationStatus, page: number, signal?: AbortSignal) =>
  list<Organization>(`/admin?status=${status}&page=${page}&size=${PAGE_SIZE}`, signal)
export const decideOrganization = (organization: string, status: OrganizationStatus, reason: string) =>
  send<Organization>(`/admin/${id(organization)}/status`, 'PUT', { status, reason: reason || null })

export const KIND_LABELS: Record<OrganizationKind, string> = {
  SHELTER: 'Refugio',
  RESCUE_GROUP: 'Grupo de rescate',
  VETERINARY: 'Veterinaria',
  PUBLIC_ENTITY: 'Entidad pública',
  OTHER: 'Otra',
}

export const STATUS_LABELS: Record<OrganizationStatus, string> = {
  PENDING: 'En revisión',
  APPROVED: 'Aprobada',
  REJECTED: 'Rechazada',
  SUSPENDED: 'Suspendida',
}

export const BATCH_LABELS: Record<Batch['status'], string> = {
  QUEUED: 'En espera',
  PROCESSING: 'En proceso',
  COMPLETED: 'Terminado',
  FAILED: 'Interrumpido',
  CANCELLED: 'Detenido',
}

export const EXPORT_LABELS: Record<ReportExport['status'], string> = {
  QUEUED: 'En preparación',
  READY: 'Lista',
  FAILED: 'No se completó',
  CANCELLED: 'Cancelada',
  EXPIRED: 'Vencida',
}

/** Column names are part of the file format, so they stay as they are and the text explains them. */
export const REQUIRED_COLUMNS = ['type', 'species', 'sex', 'size', 'ageRange', 'colors', 'description']
export const OPTIONAL_COLUMNS = ['breed', 'locality', 'latitude', 'longitude', 'locationAccuracyMeters', 'validUntil']

/** The mark at the beginning makes spreadsheets read the accents. */
export const TEMPLATE_CSV = `\uFEFF${[...REQUIRED_COLUMNS, ...OPTIONAL_COLUMNS].join(',')}\r\n`

const FIELD_LABELS: Record<string, string> = {
  type: 'tipo', species: 'especie', sex: 'sexo', size: 'tamaño', ageRange: 'edad', colors: 'colores', description: 'descripción',
  breed: 'raza', locality: 'localidad', latitude: 'latitud', longitude: 'longitud', locationAccuracyMeters: 'precisión de la ubicación',
  validUntil: 'fecha de vigencia',
}

const ROW_ERRORS: Record<string, string> = {
  REQUIRED: 'falta el valor',
  TOO_LONG: 'el texto es demasiado largo',
  NOT_ALLOWED: 'el valor no es admitido',
  INVALID_CHARACTERS: 'tiene caracteres no válidos',
  NOT_A_NUMBER: 'no es un número',
  OUT_OF_RANGE: 'el número está fuera de rango',
  LOCATION_INCOMPLETE: 'indica latitud, longitud y precisión juntas',
  NOT_A_DATE: 'no es una fecha (AAAA-MM-DD)',
  IN_THE_PAST: 'la fecha ya pasó',
  COLUMN_COUNT: 'La fila no tiene el mismo número de columnas que el encabezado',
}

export function rowErrorText(error: { field: string | null; code: string }): string {
  const text = ROW_ERRORS[error.code] ?? 'no fue aceptado'
  return error.field ? `${FIELD_LABELS[error.field] ?? error.field}: ${text}` : ROW_ERRORS[error.code] ?? 'La fila no fue aceptada'
}
