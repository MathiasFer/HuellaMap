import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import {
  fetchPrivateImage,
  isPrivateReportImage,
  type ReportImage,
  type ReportStatus,
} from '../../api'
import {
  computeRefreshDelayMs,
  getCachedPublicPhoto,
  recoverPublicPhotoFromLoadError,
  requestPublicPhoto,
} from './publicPhotoLifecycle'

export type ReportPhotoViewState = 'idle' | 'loading' | 'ready' | 'fallback'

export interface UseReportPhotoResult {
  state: ReportPhotoViewState
  src: string | null
  imageLoaded: boolean
  handleImageLoad: () => void
  handleImageError: () => void
}

interface PhotoSnapshot {
  key: string
  state: ReportPhotoViewState
  src: string | null
  expiresAtMs?: number
}

export function useReportPhoto({
  reportId,
  reportStatus,
  validUntil,
  image,
  mode = 'public',
  eager = false,
  containerRef,
}: {
  reportId: string
  reportStatus: ReportStatus
  validUntil: string
  image?: ReportImage
  mode?: 'public' | 'owner'
  eager?: boolean
  containerRef: RefObject<HTMLElement | null>
}): UseReportPhotoResult {
  const imageId = image?.id ?? null
  const activeKey = `${mode}:${reportId}:${imageId ?? 'none'}`
  const isConsentedAndPublished = Boolean(
    image &&
    reportStatus === 'PUBLISHED' &&
    (!isPrivateReportImage(image) || image.publicDisplay),
  )
  const usePrivateEndpoint = Boolean(image && mode === 'owner' && !isConsentedAndPublished)

  const [observedInView, setObservedInView] = useState(false)
  const effectiveInView = eager || typeof IntersectionObserver === 'undefined' || observedInView

  const [snapshot, setSnapshot] = useState<PhotoSnapshot>(() => {
    if (!imageId || (mode === 'public' && !isConsentedAndPublished)) {
      return { key: activeKey, state: 'fallback', src: null }
    }
    if (!usePrivateEndpoint && isConsentedAndPublished) {
      const cached = getCachedPublicPhoto(reportId, imageId)
      if (cached?.status === 'unavailable') {
        return { key: activeKey, state: 'fallback', src: null }
      }
      if (cached?.status === 'ready' && cached.url) {
        return { key: activeKey, state: 'ready', src: cached.url, expiresAtMs: cached.expiresAtMs ?? undefined }
      }
    }
    return { key: activeKey, state: eager ? 'loading' : 'idle', src: null }
  })
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null)
  const onImageError = useRef<(() => void) | null>(null)

  useEffect(() => {
    if (eager || typeof IntersectionObserver === 'undefined') {
      return
    }
    const element = containerRef.current
    if (!element) return
    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0]
        if (entry) {
          setObservedInView(entry.isIntersecting)
        }
      },
      { rootMargin: '120px 0px' },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [containerRef, eager, activeKey])

  useEffect(() => {
    if (!imageId) return

    const validUntilMs = Date.parse(validUntil)
    const isExpired = Number.isFinite(validUntilMs) && validUntilMs <= Date.now()
    const isPublicEligibleNow = isConsentedAndPublished && !isExpired

    if (mode === 'public' && !isPublicEligibleNow) {
      if (isConsentedAndPublished && isExpired) {
        const timer = setTimeout(() => {
          setSnapshot({ key: activeKey, state: 'fallback', src: null })
        }, 0)
        return () => clearTimeout(timer)
      }
      return
    }

    if (!effectiveInView) {
      return
    }

    let active = true
    let refreshTimer: ReturnType<typeof setTimeout> | undefined
    let expiryTimer: ReturnType<typeof setTimeout> | undefined
    let privateController: AbortController | null = null
    let objectUrl: string | null = null

    const loadPrivateBlob = async () => {
      setSnapshot({ key: activeKey, state: 'loading', src: null })
      privateController = new AbortController()
      try {
        const blob = await fetchPrivateImage(reportId, imageId, privateController.signal)
        if (!active) return
        objectUrl = URL.createObjectURL(blob)
        setSnapshot({ key: activeKey, state: 'ready', src: objectUrl })
      } catch {
        if (active) {
          setSnapshot({ key: activeKey, state: 'fallback', src: null })
        }
      }
    }

    const loadPrivate = () => {
      if (expiryTimer !== undefined) clearTimeout(expiryTimer)
      onImageError.current = () => setSnapshot({ key: activeKey, state: 'fallback', src: null })
      void loadPrivateBlob()
    }

    const cleanup = () => {
      active = false
      onImageError.current = null
      if (refreshTimer !== undefined) clearTimeout(refreshTimer)
      if (expiryTimer !== undefined) clearTimeout(expiryTimer)
      privateController?.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }

    if (usePrivateEndpoint || (mode === 'owner' && !isPublicEligibleNow)) {
      loadPrivate()
      return cleanup
    }

    const scheduleRefresh = (fetchedAtMs: number, expiresAtMs: number) => {
      if (refreshTimer !== undefined) clearTimeout(refreshTimer)
      if (expiryTimer !== undefined) clearTimeout(expiryTimer)
      const reachesReportDeadline = validUntilMs - expiresAtMs < 2_000
      expiryTimer = setTimeout(() => {
        if (!active) return
        if (mode === 'owner' && reachesReportDeadline) loadPrivate()
        else setSnapshot({ key: activeKey, state: 'fallback', src: null })
      }, Math.max(0, expiresAtMs - Date.now()))

      const delayMs = reachesReportDeadline ? null : computeRefreshDelayMs(fetchedAtMs, expiresAtMs)
      if (delayMs !== null) {
        refreshTimer = setTimeout(() => {
          if (active) void loadPublicUrl(true)
        }, delayMs)
      }
    }

    const displayPublicPhoto = (resolved: Awaited<ReturnType<typeof requestPublicPhoto>>) => {
      if (!active) return
      if (resolved.status === 'ready' && resolved.url && resolved.expiresAtMs !== null && resolved.fetchedAtMs !== null) {
        setSnapshot({ key: activeKey, state: 'ready', src: resolved.url, expiresAtMs: resolved.expiresAtMs })
        scheduleRefresh(resolved.fetchedAtMs, resolved.expiresAtMs)
        return
      }
      if (mode === 'owner') {
        loadPrivate()
        return
      }
      setSnapshot({ key: activeKey, state: 'fallback', src: null })
    }

    const loadPublicUrl = async (forceRefresh: boolean) => {
      if (!forceRefresh) setSnapshot({ key: activeKey, state: 'loading', src: null })
      displayPublicPhoto(await requestPublicPhoto(reportId, imageId, { forceRefresh }))
    }

    onImageError.current = () => {
      if (refreshTimer !== undefined) clearTimeout(refreshTimer)
      if (expiryTimer !== undefined) clearTimeout(expiryTimer)
      setSnapshot({ key: activeKey, state: 'loading', src: null })
      void recoverPublicPhotoFromLoadError(reportId, imageId).then(displayPublicPhoto)
    }
    void loadPublicUrl(false)

    return cleanup
  }, [activeKey, effectiveInView, imageId, isConsentedAndPublished, mode, reportId, usePrivateEndpoint, validUntil])

  // Intentional wall-clock read: never expose a signed photo URL past its expiry, even if a
  // background-throttled timer has not fired yet. This guard is part of the HM-29 behavior.
  // oxlint-disable-next-line react/purity
  const sourceExpired = snapshot.expiresAtMs !== undefined && snapshot.expiresAtMs <= Date.now()
  const currentSnapshot: PhotoSnapshot = !imageId || (mode === 'public' && !isConsentedAndPublished)
    ? { key: activeKey, state: 'fallback', src: null }
    : snapshot.key === activeKey && effectiveInView && !sourceExpired
      ? snapshot
      : { key: activeKey, state: eager ? 'loading' : 'idle', src: null }

  const handleImageLoad = useCallback(() => {
    setLoadedSrc(currentSnapshot.src)
  }, [currentSnapshot.src])

  const handleImageError = useCallback(() => {
    onImageError.current?.()
  }, [])

  return {
    state: currentSnapshot.state,
    src: currentSnapshot.src,
    imageLoaded: Boolean(currentSnapshot.src && loadedSrc === currentSnapshot.src),
    handleImageLoad,
    handleImageError,
  }
}
