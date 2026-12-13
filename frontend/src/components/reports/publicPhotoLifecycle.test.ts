import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getPublicImageUrl } from '../../api'
import {
  clearPublicPhotoCache,
  computeRefreshDelayMs,
  getCachedPublicPhoto,
  isCachedPhotoFresh,
  recoverPublicPhotoFromLoadError,
  requestPublicPhoto,
} from './publicPhotoLifecycle'

vi.mock('../../auth', () => ({
  getAccessToken: vi.fn(),
  getOptionalAccessToken: vi.fn(),
}))

vi.mock('../../api', async () => {
  const actual = await vi.importActual<typeof import('../../api')>('../../api')
  return {
    ...actual,
    getPublicImageUrl: vi.fn(),
  }
})

describe('public photo signed URL lifecycle', () => {
  beforeEach(() => {
    clearPublicPhotoCache()
    vi.clearAllMocks()
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-07T18:00:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('deduplicates concurrent requests and reuses fresh in-memory URLs without modifying them', async () => {
    const signedUrl = 'http://127.0.0.1:8333/huellamap-reports/report-images/img-1?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=sig1'
    const expiresAt = new Date(Date.now() + 600_000).toISOString()

    let resolveRequest!: (value: { url: string; expiresAt: string }) => void
    vi.mocked(getPublicImageUrl).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveRequest = resolve
      }),
    )

    const first = requestPublicPhoto('report-1', 'img-1')
    const second = requestPublicPhoto('report-1', 'img-1')

    expect(getPublicImageUrl).toHaveBeenCalledTimes(1)
    resolveRequest({ url: signedUrl, expiresAt })

    const [res1, res2] = await Promise.all([first, second])
    expect(res1.status).toBe('ready')
    expect(res1.url).toBe(signedUrl)
    expect(res2.url).toBe(signedUrl)

    const third = await requestPublicPhoto('report-1', 'img-1')
    expect(third.url).toBe(signedUrl)
    expect(getPublicImageUrl).toHaveBeenCalledTimes(1)
  })

  it('respects expiresAt and refreshes only after the URL nears expiration', async () => {
    const firstUrl = 'http://127.0.0.1:8333/huellamap-reports/img-1?sig=1'
    const secondUrl = 'http://127.0.0.1:8333/huellamap-reports/img-1?sig=2'
    const expiresAt1 = new Date(Date.now() + 60_000).toISOString()

    vi.mocked(getPublicImageUrl).mockResolvedValueOnce({ url: firstUrl, expiresAt: expiresAt1 })
    const initial = await requestPublicPhoto('report-1', 'img-1')
    expect(initial.url).toBe(firstUrl)

    const delay = computeRefreshDelayMs(initial.fetchedAtMs!, initial.expiresAtMs!)
    expect(delay).toBe(54_000)

    vi.advanceTimersByTime(53_000)
    expect(getCachedPublicPhoto('report-1', 'img-1')?.url).toBe(firstUrl)

    vi.advanceTimersByTime(2_000)
    expect(getCachedPublicPhoto('report-1', 'img-1')).toBeNull()

    const expiresAt2 = new Date(Date.now() + 60_000).toISOString()
    vi.mocked(getPublicImageUrl).mockResolvedValueOnce({ url: secondUrl, expiresAt: expiresAt2 })
    const refreshed = await requestPublicPhoto('report-1', 'img-1')
    expect(refreshed.url).toBe(secondUrl)
    expect(getPublicImageUrl).toHaveBeenCalledTimes(2)
  })

  it('marks 404 responses as unavailable and avoids repeat requests', async () => {
    vi.mocked(getPublicImageUrl).mockRejectedValueOnce(new ApiError(404, 'Not found'))

    const first = await requestPublicPhoto('report-closed', 'img-1')
    expect(first).toEqual({
      status: 'unavailable',
      url: null,
      expiresAtMs: null,
      fetchedAtMs: null,
    })

    const second = await requestPublicPhoto('report-closed', 'img-1')
    expect(second.status).toBe('unavailable')
    expect(getPublicImageUrl).toHaveBeenCalledTimes(1)
  })

  it('rechecks an unavailable photo after the negative cache expires', async () => {
    vi.mocked(getPublicImageUrl).mockRejectedValueOnce(new ApiError(404, 'Not found'))
    await requestPublicPhoto('report-1', 'img-1')
    vi.advanceTimersByTime(30_000)
    vi.mocked(getPublicImageUrl).mockResolvedValueOnce({
      url: 'http://127.0.0.1:8333/example',
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
    })
    expect((await requestPublicPhoto('report-1', 'img-1')).status).toBe('ready')
    expect(getPublicImageUrl).toHaveBeenCalledTimes(2)
  })

  it('rejects already-expired URLs without scheduling refresh', async () => {
    const expiredAt = new Date(Date.now() - 5_000).toISOString()
    vi.mocked(getPublicImageUrl).mockResolvedValueOnce({
      url: 'http://127.0.0.1:8333/huellamap-reports/expired',
      expiresAt: expiredAt,
    })

    const expiredResult = await requestPublicPhoto('report-exp', 'img-exp')
    expect(expiredResult.status).toBe('unavailable')
    expect(computeRefreshDelayMs(Date.now(), Date.parse(expiredAt))).toBeNull()
  })

  it('prevents infinite refresh loops on repeated image load errors', async () => {
    vi.mocked(getPublicImageUrl).mockResolvedValue({
      url: 'http://127.0.0.1:8333/huellamap-reports/broken',
      expiresAt: new Date(Date.now() + 120_000).toISOString(),
    })

    await requestPublicPhoto('report-err', 'img-err')
    const recovery1 = await recoverPublicPhotoFromLoadError('report-err', 'img-err')
    expect(recovery1.status).toBe('ready')

    const recovery2 = await recoverPublicPhotoFromLoadError('report-err', 'img-err')
    expect(recovery2.status).toBe('unavailable')
    expect(getPublicImageUrl).toHaveBeenCalledTimes(2)
  })

  it('keeps signed URLs in memory only without logging or persisting to browser storage', async () => {
    const signedUrl = 'http://127.0.0.1:8333/huellamap-reports/secret-sig'
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => undefined)
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const setItemSpy = vi.fn()
    vi.stubGlobal('localStorage', { setItem: setItemSpy })
    vi.stubGlobal('sessionStorage', { setItem: setItemSpy })

    vi.mocked(getPublicImageUrl).mockResolvedValueOnce({
      url: signedUrl,
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
    })

    await requestPublicPhoto('report-mem', 'img-mem')

    expect(logSpy).not.toHaveBeenCalled()
    expect(warnSpy).not.toHaveBeenCalled()
    expect(errorSpy).not.toHaveBeenCalled()
    expect(setItemSpy).not.toHaveBeenCalled()

    logSpy.mockRestore()
    warnSpy.mockRestore()
    errorSpy.mockRestore()
    vi.unstubAllGlobals()
  })

  it('never marks an expired snapshot as fresh', () => {
    const now = Date.now()
    expect(isCachedPhotoFresh({
      status: 'ready',
      url: 'http://127.0.0.1:8333/huellamap-reports/a',
      fetchedAtMs: now - 60_000,
      expiresAtMs: now - 1_000,
    }, now)).toBe(false)
  })
})
