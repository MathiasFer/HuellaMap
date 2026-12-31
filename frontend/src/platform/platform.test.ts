// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.resetModules()
  delete (window as unknown as { Capacitor?: unknown }).Capacitor
})

async function loadPlatform(platform?: string) {
  if (platform) vi.stubEnv('VITE_PLATFORM', platform)
  return import('./platform')
}

describe('platform', () => {
  it('defaults to the web build and ignores unknown values', async () => {
    expect((await loadPlatform()).PLATFORM).toBe('web')
    vi.resetModules()
    expect((await loadPlatform('ios')).IS_NATIVE).toBe(false)
  })

  it('maps native redirects to the in-app callback with the same query', async () => {
    const { callbackRouteFor } = await loadPlatform()
    expect(callbackRouteFor('com.huellamap.app://auth/callback?code=abc&state=xyz&iss=https%3A%2F%2Fqa', '/oidc/callback'))
      .toBe('/oidc/callback?code=abc&state=xyz&iss=https%3A%2F%2Fqa')
    expect(callbackRouteFor('http://127.0.0.1:49152/oauth/callback?error=access_denied&state=s', '/oidc/callback'))
      .toBe('/oidc/callback?error=access_denied&state=s')
    expect(callbackRouteFor('not a url', '/oidc/callback')).toBeNull()
  })

  it('opens identity URLs in Custom Tabs on Android and replays only registered redirects', async () => {
    const open = vi.fn(async () => undefined)
    const close = vi.fn(async () => undefined)
    let handler: ((data: { url: string }) => void) | undefined
    const addListener = vi.fn(async (_event: string, listener: (data: { url: string }) => void) => {
      handler = listener
      return { remove: async () => undefined }
    })
    ;(window as unknown as { Capacitor: unknown }).Capacitor = {
      isNativePlatform: () => true,
      Plugins: { Browser: { open, close }, App: { addListener } },
    }
    const replace = vi.fn()
    vi.stubGlobal('location', { ...window.location, replace, assign: vi.fn() })
    const platform = await loadPlatform('android')
    await platform.openInSystemBrowser('https://qa.example/auth')
    expect(open).toHaveBeenCalledWith({ url: 'https://qa.example/auth' })

    platform.listenForNativeRedirects('com.huellamap.app://auth/callback', 'com.huellamap.app://auth/logout')
    handler!({ url: 'com.huellamap.app://auth/callback?code=c&state=s' })
    expect(replace).toHaveBeenLastCalledWith('/oidc/callback?code=c&state=s')
    handler!({ url: 'com.huellamap.app://auth/logout?state=s' })
    expect(replace).toHaveBeenLastCalledWith('/')
    handler!({ url: 'com.huellamap.app://somewhere/else?code=c' })
    expect(replace).toHaveBeenCalledTimes(2)
    expect(close).toHaveBeenCalledTimes(3)
    vi.unstubAllGlobals()
  })

  it('opens the default browser through window.open on Windows', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    const platform = await loadPlatform('desktop')
    await platform.openInSystemBrowser('https://qa.example/auth')
    expect(open).toHaveBeenCalledWith('https://qa.example/auth', '_blank', 'noopener')
    open.mockRestore()
  })
})

describe('API base URL', () => {
  it('keeps same-origin paths by default and prefixes the configured HTTPS origin', async () => {
    const { apiUrl } = await import('../apiBase')
    expect(apiUrl('/api/reports?page=0')).toBe('/api/reports?page=0')
    vi.stubEnv('VITE_API_BASE_URL', 'https://qa.example')
    expect(apiUrl('/api/reports?page=0')).toBe('https://qa.example/api/reports?page=0')
    expect(apiUrl('https://gateway.example/api/search/reports')).toBe('https://gateway.example/api/search/reports')
  })

  it('saves a file with a download, or with the share sheet on Android', async () => {
    const createObjectURL = vi.fn(() => 'blob:x')
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    await (await loadPlatform('desktop')).saveFile('a.csv', new Blob(['hola']))
    expect(click).toHaveBeenCalledTimes(1)
    vi.resetModules()

    const writeFile = vi.fn(async () => ({ uri: 'file:///cache/a.csv' }))
    const share = vi.fn(async () => { throw new Error('Share canceled') })
    ;(window as unknown as { Capacitor: unknown }).Capacitor = { isNativePlatform: () => true, Plugins: { Filesystem: { writeFile }, Share: { share } } }
    await (await loadPlatform('android')).saveFile('a.csv', new Blob(['hola']))
    expect(writeFile).toHaveBeenCalledWith({ path: 'a.csv', data: btoa('hola'), directory: 'CACHE' })
    expect(share).toHaveBeenCalledWith({ title: 'a.csv', files: ['file:///cache/a.csv'] })
    expect(click).toHaveBeenCalledTimes(1)
    share.mockRejectedValueOnce(new Error('No activity'))
    await expect((await loadPlatform('android')).saveFile('a.csv', new Blob(['hola']))).rejects.toThrow('No pudimos compartir')
  })
})
