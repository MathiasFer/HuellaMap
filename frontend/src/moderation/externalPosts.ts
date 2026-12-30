import {
  ApiError, request, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE, type ReportType, type Sex, type Species,
} from '../api'

export type PostState = 'PENDING' | 'PUBLISHED' | 'SOURCE_ADDED' | 'REJECTED' | 'WITHDRAWN'
export type DecisionAction = 'PUBLISH' | 'ADD_SOURCE' | 'LINK' | 'REJECT' | 'WITHDRAW' | 'KEEP'
export type MatchResult = 'EXACT_DUPLICATE' | 'PROBABLE_DUPLICATE' | 'RELATED' | 'NEW'

export interface PostProposal {
  type?: ReportType | null
  species?: Species | null
  sex?: Sex | null
  size?: string | null
  ageRange?: string | null
  colors?: string[] | null
  description?: string | null
  locality?: string | null
  latitude?: number | null
  longitude?: number | null
}

export interface PostMatch {
  kind: 'NATIVE' | 'EXTERNAL'
  id: string
  result: MatchResult
  score: number
  conflicts: string[]
}

export interface ExternalPost {
  postId: string
  revision: number
  state: PostState
  needsReview: boolean
  result: MatchResult
  duplicateOf?: { kind: 'NATIVE' | 'EXTERNAL'; id: string } | null
  reasons: string[]
  matches: PostMatch[]
  /** Missing after a withdrawal: the service erases it. */
  proposal?: PostProposal | null
  sources: { platform: string; url: string; name?: string | null; publishedAt: string }[]
  postedAt?: string | null
  reportId?: string | null
  receivedAt: string
  decisions?: { action: string; automatic: boolean; note?: string | null; createdAt: string; reportId?: string | null }[]
}

export interface PostChanges {
  type?: ReportType
  species?: Species
  sex?: Sex
  size?: string
  ageRange?: string
  colors?: string[]
  description?: string
  locality?: string
  latitude?: number
  longitude?: number
}

export interface Decision {
  action: DecisionAction
  /** The revision that was read. A newer one refuses the decision. */
  revision: number
  note: string
  reportId?: string
  changes?: PostChanges
}

export const POSTS_PAGE_SIZE = 20
const BASE = '/api/reports/admin/external-posts'

export async function listExternalPosts(query: string, page: number, signal?: AbortSignal): Promise<ExternalPost[]> {
  const posts = await request<ExternalPost[]>(`${BASE}?${query}&page=${page}&size=${POSTS_PAGE_SIZE}`, { signal }, 'required')
  if (!Array.isArray(posts)) throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  return posts
}

export const getExternalPost = (postId: string, signal?: AbortSignal) =>
  request<ExternalPost>(`${BASE}/${encodeURIComponent(postId)}`, { signal }, 'required')

export const getPublicationSettings = (signal?: AbortSignal) =>
  request<{ autoPublish: boolean; allowed: boolean }>(`${BASE}/settings`, { signal }, 'required')

export async function decideExternalPost(postId: string, decision: Decision): Promise<ExternalPost> {
  try {
    return await request<ExternalPost>(`${BASE}/${encodeURIComponent(postId)}/decisions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(decision),
    }, 'required')
  } catch (cause) {
    if (!(cause instanceof ApiError)) throw cause
    if (cause.status === 409) {
      throw new ApiError(409, decision.action === 'ADD_SOURCE'
        ? 'El reporte debe existir, estar activo y ser del mismo tipo. Si la publicación cambió, actualiza la página.'
        : 'La publicación cambió o ya no admite esta decisión. Actualiza la página antes de decidir.')
    }
    if (cause.status === 422) {
      throw new ApiError(422, 'Indica tipo, especie y descripción, y quita teléfonos, correos o enlaces del texto.')
    }
    if (cause.status === 400) throw new ApiError(400, 'Revisa los datos de la decisión e inténtalo nuevamente.')
    throw cause
  }
}

/** The decisions that the service accepts in each state. */
export function actionsFor(state: PostState): DecisionAction[] {
  if (state === 'PENDING') return ['PUBLISH', 'ADD_SOURCE', 'REJECT', 'WITHDRAW']
  if (state === 'PUBLISHED') return ['KEEP', 'LINK', 'WITHDRAW']
  if (state === 'SOURCE_ADDED') return ['KEEP', 'WITHDRAW']
  return []
}

/** Accepts the identifier of a report or the address of its page. */
export function readReportId(text: string): string | null {
  return text.trim().match(/(?:^|\/reports\/)([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:[/?#]|$)/i)?.[1]?.toLowerCase() ?? null
}

export const STATE_LABELS: Record<PostState, string> = {
  PENDING: 'Pendiente',
  PUBLISHED: 'Publicada',
  SOURCE_ADDED: 'Añadida a un reporte',
  REJECTED: 'Rechazada',
  WITHDRAWN: 'Retirada',
}

export const RESULT_LABELS: Record<MatchResult, string> = {
  EXACT_DUPLICATE: 'Duplicado exacto',
  PROBABLE_DUPLICATE: 'Posible duplicado',
  RELATED: 'Caso relacionado',
  NEW: 'Sin coincidencias',
}

export const ACTION_LABELS: Record<DecisionAction, string> = {
  PUBLISH: 'Publicar como reporte',
  ADD_SOURCE: 'Añadir como fuente de un reporte',
  LINK: 'Relacionar con otro reporte',
  REJECT: 'Rechazar',
  WITHDRAW: 'Retirar',
  KEEP: 'Mantener sin cambios',
}

export const ACTION_HELP: Record<DecisionAction, string> = {
  PUBLISH: 'Crea un reporte nuevo con los datos de abajo. No incluye fotografías.',
  ADD_SOURCE: 'Es el mismo caso de un reporte que ya existe: solo se añade su enlace.',
  LINK: 'Son casos distintos que pueden tener relación. No se fusionan.',
  REJECT: 'No se publicará. Esta decisión no se puede deshacer.',
  WITHDRAW: 'El original desapareció o su autor lo pidió. Se borra su contenido, se retira su reporte y no se puede deshacer.',
  KEEP: 'Revisaste la publicación y todo sigue igual.',
}

const REASONS: Record<string, string> = {
  low_relevance: 'Quizá no trata de una mascota perdida, encontrada, avistada o en adopción',
  low_confidence: 'La clasificación es poco segura',
  unknown_type: 'No se sabe el tipo de reporte',
  unknown_species: 'No se sabe la especie',
  unknown_location: 'No se sabe el lugar',
  unknown_description: 'Falta la descripción',
  suspected_duplicate: 'Puede repetir otro caso',
  duplicate_not_available: 'El reporte que repite ya no está activo o es de otro tipo',
  contradictory_evidence: 'Hay datos que se contradicen',
  possible_contact_data: 'El texto parece tener datos de contacto',
  image_not_compared: 'No se pudo comparar la fotografía',
  case_may_be_closed: 'El caso parecido puede estar cerrado',
  native_report_arrived: 'Una persona publicó un caso parecido en HuellaMap',
  old_post: 'La publicación es antigua',
  invalid_date: 'La fecha no es válida',
}

/** Several codes of the pipeline can mean the same for a person, so repeated texts appear once. */
export function reasonTexts(codes: string[]): string[] {
  return [...new Set(codes.filter((code) => code !== 'policy_disabled').map((code) => REASONS[code]
    ?? (code.startsWith('enrichment_') ? 'La extracción automática tuvo dudas' : 'Otra comprobación pide revisarla')))]
}

const CONFLICTS: Record<string, string> = {
  species: 'especie', sex: 'sexo', size: 'tamaño', colors: 'colores', distance: 'distancia', date: 'fecha', type: 'tipo',
  status: 'estado del caso', incident: 'circunstancias',
}

export function conflictText(conflicts: string[]): string {
  return conflicts.map((conflict) => CONFLICTS[conflict] ?? 'otro dato').join(', ')
}
