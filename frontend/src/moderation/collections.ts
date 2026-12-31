import { ApiError, request, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE } from '../api'

export type RunState = 'REQUESTED' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'INTERRUPTED'

export interface CollectionRun {
  runId: string
  state: RunState
  reason: string | null
  requestedAt: string
  startedAt: string | null
  finishedAt: string | null
  sourcesTotal: number
  sourcesDone: number
  postsFound: number
  postsStored: number
  failures: number
}

interface Interval { since: string; until: string }

export interface CollectionStatus {
  pendingEvents: number
  sources: number
  sourcesNeverRead: number
  earliestDate: string
  windowHours: number
  pending: Interval | null
  /** Never read and already outside the window: it can no longer be collected. */
  missed: Interval | null
  active: CollectionRun | null
  recent: CollectionRun[]
}

export async function getCollectionStatus(signal?: AbortSignal): Promise<CollectionStatus> {
  const status = await request<CollectionStatus>('/api/scraper/status', { signal }, 'required')
  if (!Array.isArray(status?.recent)) throw new ApiError(200, UNREADABLE_RESPONSE, UNREADABLE_RESPONSE_CODE)
  return status
}

export async function startCollection(): Promise<void> {
  try {
    await request<CollectionRun>('/api/scraper/collections', { method: 'POST' }, 'required')
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409) {
      throw new ApiError(409, 'Ya hay una recolección en curso, o no hay fuentes autorizadas.')
    }
    throw cause
  }
}

export const RUN_LABELS: Record<RunState, string> = {
  REQUESTED: 'En espera',
  RUNNING: 'En curso',
  COMPLETED: 'Completada',
  FAILED: 'Con fallos',
  INTERRUPTED: 'Interrumpida',
}

const REASONS: Record<string, string> = {
  SESSION_EXPIRED: 'La sesión de la cuenta venció: hay que guardar una nueva.',
  INCOMPLETE_READING: 'Alguna fuente no se leyó completa. Su intervalo sigue pendiente.',
  SOURCE_FAILED: 'Alguna fuente no se pudo leer. Su intervalo sigue pendiente.',
  SOURCE_REFUSED: 'Alguna fuente no se leyó porque su autorización no está vigente.',
  NO_AUTHORIZED_SOURCES: 'No hay fuentes con autorización vigente.',
  NOT_STARTED: 'El recolector no tomó el pedido a tiempo. Puedes pedirla otra vez.',
  INTERRUPTED: 'El servicio se detuvo. Lo que faltó sigue pendiente.',
}

export const reasonText = (reason: string | null) => reason ? REASONS[reason] ?? 'Ocurrió un problema inesperado. Lo que faltó sigue pendiente.' : ''
