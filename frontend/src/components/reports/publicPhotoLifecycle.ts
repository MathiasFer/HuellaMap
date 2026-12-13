import { ApiError, getPublicImageUrl, type PublicPhotoAccess } from '../../api'

export type PublicPhotoStatus = 'ready' | 'unavailable' | 'error'

export interface PublicPhotoResolution {
  status: PublicPhotoStatus
  url: string | null
  expiresAtMs: number | null
  fetchedAtMs: number | null
}

interface CacheEntry {
  status: PublicPhotoStatus
  url: string | null
  expiresAtMs: number | null
  fetchedAtMs: number | null
  inFlight: Promise<PublicPhotoResolution> | null
  recoveryAttempts: number
  lastRecoveryAtMs: number
  retryAfterMs?: number
}

const MAX_REFRESH_LEAD_MS = 10_000
const MIN_REFRESH_DELAY_MS = 2_000
const ERROR_RECOVERY_COOLDOWN_MS = 5_000
const MAX_ERROR_RECOVERY_ATTEMPTS = 1
const UNAVAILABLE_RETRY_DELAY_MS = 30_000
const MAX_CACHE_ENTRIES = 128

const photoCache = new Map<string, CacheEntry>()

function cacheKey(reportId: string, imageId: string): string {
  return `${reportId}:${imageId}`
}

function readEntry(key: string, nowMs: number): CacheEntry | undefined {
  const entry = photoCache.get(key)
  if (entry && !entry.inFlight && (
    (entry.retryAfterMs !== undefined && entry.retryAfterMs <= nowMs) ||
    (entry.expiresAtMs !== null && entry.expiresAtMs <= nowMs)
  )) {
    photoCache.delete(key)
    return undefined
  }
  return entry
}

function trimCache(): void {
  if (photoCache.size <= MAX_CACHE_ENTRIES) return
  for (const [key, entry] of photoCache) {
    if (!entry.inFlight) photoCache.delete(key)
    if (photoCache.size <= MAX_CACHE_ENTRIES) break
  }
}

export function clearPublicPhotoCache(): void {
  photoCache.clear()
}

export function computeRefreshLeadMs(fetchedAtMs: number, expiresAtMs: number): number {
  const ttlMs = expiresAtMs - fetchedAtMs
  if (ttlMs <= MIN_REFRESH_DELAY_MS) return 0
  return Math.min(MAX_REFRESH_LEAD_MS, Math.floor(ttlMs * 0.1))
}

export function computeRefreshDelayMs(
  fetchedAtMs: number,
  expiresAtMs: number,
  nowMs = Date.now(),
): number | null {
  if (!Number.isFinite(expiresAtMs) || expiresAtMs <= nowMs) {
    return null
  }
  const ttlMs = expiresAtMs - fetchedAtMs
  if (ttlMs <= MIN_REFRESH_DELAY_MS) {
    return null
  }
  const leadMs = computeRefreshLeadMs(fetchedAtMs, expiresAtMs)
  const refreshAtMs = expiresAtMs - leadMs
  return Math.max(MIN_REFRESH_DELAY_MS, refreshAtMs - nowMs)
}

export function isCachedPhotoFresh(
  entry: Pick<PublicPhotoResolution, 'status' | 'url' | 'expiresAtMs' | 'fetchedAtMs'>,
  nowMs = Date.now(),
): boolean {
  if (entry.status !== 'ready' || !entry.url || entry.expiresAtMs === null || entry.fetchedAtMs === null) {
    return false
  }
  const leadMs = computeRefreshLeadMs(entry.fetchedAtMs, entry.expiresAtMs)
  return entry.expiresAtMs - leadMs > nowMs
}

function isTerminalHttpError(cause: unknown): boolean {
  return cause instanceof ApiError && (
    cause.status === 400 ||
    cause.status === 403 ||
    cause.status === 404 ||
    cause.status === 410
  )
}

function parseAccess(access: PublicPhotoAccess, fetchedAtMs: number): PublicPhotoResolution {
  const expiresAtMs = Date.parse(access.expiresAt)
  if (!access.url || !Number.isFinite(expiresAtMs) || expiresAtMs <= fetchedAtMs) {
    return {
      status: 'unavailable',
      url: null,
      expiresAtMs: null,
      fetchedAtMs: null,
    }
  }
  return {
    status: 'ready',
    url: access.url,
    expiresAtMs,
    fetchedAtMs,
  }
}

export function getCachedPublicPhoto(
  reportId: string,
  imageId: string,
  nowMs = Date.now(),
): PublicPhotoResolution | null {
  const entry = readEntry(cacheKey(reportId, imageId), nowMs)
  if (!entry) return null
  if (entry.status === 'unavailable') {
    return {
      status: 'unavailable',
      url: null,
      expiresAtMs: null,
      fetchedAtMs: null,
    }
  }
  if (isCachedPhotoFresh(entry, nowMs)) {
    return {
      status: 'ready',
      url: entry.url,
      expiresAtMs: entry.expiresAtMs,
      fetchedAtMs: entry.fetchedAtMs,
    }
  }
  return null
}

export function requestPublicPhoto(
  reportId: string,
  imageId: string,
  options: { forceRefresh?: boolean; nowMs?: number } = {},
): Promise<PublicPhotoResolution> {
  const key = cacheKey(reportId, imageId)
  const nowMs = options.nowMs ?? Date.now()
  const existing = readEntry(key, nowMs)

  if (existing?.status === 'unavailable') {
    return Promise.resolve({
      status: 'unavailable',
      url: null,
      expiresAtMs: null,
      fetchedAtMs: null,
    })
  }

  if (existing?.inFlight) {
    return existing.inFlight
  }

  if (!options.forceRefresh && existing && isCachedPhotoFresh(existing, nowMs)) {
    return Promise.resolve({
      status: 'ready',
      url: existing.url,
      expiresAtMs: existing.expiresAtMs,
      fetchedAtMs: existing.fetchedAtMs,
    })
  }

  const recoveryAttempts = existing?.recoveryAttempts ?? 0
  const lastRecoveryAtMs = existing?.lastRecoveryAtMs ?? 0

  const inFlight = getPublicImageUrl(reportId, imageId)
    .then((access) => {
      const fetchedAtMs = Date.now()
      const resolved = parseAccess(access, fetchedAtMs)
      photoCache.set(key, {
        ...resolved,
        inFlight: null,
        recoveryAttempts: resolved.status === 'ready' ? recoveryAttempts : MAX_ERROR_RECOVERY_ATTEMPTS,
        lastRecoveryAtMs,
        retryAfterMs: resolved.status === 'unavailable' ? fetchedAtMs + UNAVAILABLE_RETRY_DELAY_MS : undefined,
      })
      trimCache()
      return resolved
    })
    .catch((cause: unknown) => {
      const status: PublicPhotoStatus = isTerminalHttpError(cause) ? 'unavailable' : 'error'
      const resolved: PublicPhotoResolution = {
        status,
        url: null,
        expiresAtMs: null,
        fetchedAtMs: null,
      }
      if (status === 'unavailable') {
        photoCache.set(key, {
          ...resolved,
          inFlight: null,
          recoveryAttempts: MAX_ERROR_RECOVERY_ATTEMPTS,
          lastRecoveryAtMs,
          retryAfterMs: Date.now() + UNAVAILABLE_RETRY_DELAY_MS,
        })
        trimCache()
      } else {
        photoCache.delete(key)
      }
      return resolved
    })

  photoCache.set(key, {
    status: existing?.status ?? 'error',
    url: existing?.url ?? null,
    expiresAtMs: existing?.expiresAtMs ?? null,
    fetchedAtMs: existing?.fetchedAtMs ?? null,
    inFlight,
    recoveryAttempts,
    lastRecoveryAtMs,
  })

  return inFlight
}

export function recoverPublicPhotoFromLoadError(
  reportId: string,
  imageId: string,
  nowMs = Date.now(),
): Promise<PublicPhotoResolution> {
  const key = cacheKey(reportId, imageId)
  const existing = readEntry(key, nowMs)

  if (existing?.inFlight) {
    return existing.inFlight
  }

  if (
    existing?.status === 'unavailable' ||
    (existing && existing.recoveryAttempts >= MAX_ERROR_RECOVERY_ATTEMPTS) ||
    (existing && nowMs - existing.lastRecoveryAtMs < ERROR_RECOVERY_COOLDOWN_MS)
  ) {
    const unavailable: PublicPhotoResolution = {
      status: 'unavailable',
      url: null,
      expiresAtMs: null,
      fetchedAtMs: null,
    }
    photoCache.set(key, {
      ...unavailable,
      inFlight: null,
      recoveryAttempts: MAX_ERROR_RECOVERY_ATTEMPTS,
      lastRecoveryAtMs: existing?.lastRecoveryAtMs ?? nowMs,
      retryAfterMs: existing?.retryAfterMs ?? nowMs + UNAVAILABLE_RETRY_DELAY_MS,
    })
    trimCache()
    return Promise.resolve(unavailable)
  }

  photoCache.set(key, {
    status: existing?.status ?? 'error',
    url: null,
    expiresAtMs: null,
    fetchedAtMs: null,
    inFlight: null,
    recoveryAttempts: (existing?.recoveryAttempts ?? 0) + 1,
    lastRecoveryAtMs: nowMs,
  })

  return requestPublicPhoto(reportId, imageId, { forceRefresh: true, nowMs })
}
