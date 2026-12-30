/**
 * Runtime target of this build. The same React application is packaged for the browser, for
 * Android (Capacitor) and for Windows (Electron); only configuration and this thin layer differ.
 */
export type Platform = 'web' | 'android' | 'desktop'

function readPlatform(value: string | undefined): Platform {
  return value === 'android' || value === 'desktop' ? value : 'web'
}

export const PLATFORM: Platform = readPlatform(import.meta.env.VITE_PLATFORM)
export const IS_NATIVE = PLATFORM !== 'web'

interface CapacitorPluginListener {
  remove: () => Promise<void>
}

interface CapacitorGlobal {
  isNativePlatform?: () => boolean
  Plugins: {
    App?: {
      addListener: (event: 'appUrlOpen', handler: (data: { url: string }) => void) => Promise<CapacitorPluginListener>
    }
    Browser?: {
      open: (options: { url: string; presentationStyle?: 'fullscreen' | 'popover' }) => Promise<void>
      close: () => Promise<void>
    }
    Filesystem?: {
      writeFile: (options: { path: string; data: string; directory: 'CACHE' }) => Promise<{ uri: string }>
    }
    Share?: {
      share: (options: { title: string; files: string[] }) => Promise<unknown>
    }
  }
}

/** Capacitor injects its bridge into the packaged WebView; the web build never has it. */
export function capacitor(): CapacitorGlobal | null {
  const candidate = (window as unknown as { Capacitor?: CapacitorGlobal }).Capacitor
  return candidate?.isNativePlatform?.() ? candidate : null
}

/**
 * Opens an identity-provider URL in the system browser, as RFC 8252 requires for native apps:
 * Android Custom Tabs through the Capacitor Browser plugin, or the default browser on Windows,
 * where the Electron main process turns this window.open into shell.openExternal.
 */
export async function openInSystemBrowser(url: string): Promise<void> {
  if (PLATFORM === 'android') {
    const browser = capacitor()?.Plugins.Browser
    if (!browser) throw new Error('El navegador del sistema no está disponible.')
    await browser.open({ url })
    return
  }
  if (PLATFORM === 'desktop') {
    window.open(url, '_blank', 'noopener')
    return
  }
  window.location.assign(url)
}

function base64Of(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
    reader.onerror = () => reject(new Error('No pudimos leer el archivo.'))
    reader.readAsDataURL(blob)
  })
}

/**
 * Gives a generated file to the person. The Android WebView ignores downloads, so there the file goes to the private
 * cache and the system share sheet decides where to keep it.
 */
export async function saveFile(name: string, blob: Blob): Promise<void> {
  if (PLATFORM === 'android') {
    const plugins = capacitor()?.Plugins
    if (!plugins?.Filesystem || !plugins.Share) throw new Error('No pudimos guardar el archivo en este dispositivo.')
    const { uri } = await plugins.Filesystem.writeFile({ path: name, data: await base64Of(blob), directory: 'CACHE' })
    try {
      await plugins.Share.share({ title: name, files: [uri] })
    } catch (cause) {
      if (!(cause instanceof Error && /cancel/i.test(cause.message))) throw new Error('No pudimos compartir el archivo.')
    }
    return
  }
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/** Same query string and fragment, delivered to the in-app OIDC callback route. */
export function callbackRouteFor(nativeUrl: string, route: string): string | null {
  try {
    const parsed = new URL(nativeUrl)
    return `${route}${parsed.search}${parsed.hash}`
  } catch {
    return null
  }
}

/**
 * Android only: the system browser returns to com.huellamap.app://auth/... through an intent
 * filter. The callback is replayed inside the app so the existing /oidc/callback page completes
 * the PKCE exchange with the state stored before the browser opened.
 */
export function listenForNativeRedirects(redirectUri: string, postLogoutRedirectUri: string): void {
  if (PLATFORM !== 'android') return
  const native = capacitor()
  if (!native?.Plugins.App) return
  void native.Plugins.App.addListener('appUrlOpen', ({ url }) => {
    void native.Plugins.Browser?.close().catch(() => undefined)
    if (redirectUri && url.startsWith(redirectUri)) {
      const route = callbackRouteFor(url, '/oidc/callback')
      if (route) window.location.replace(route)
      return
    }
    if (postLogoutRedirectUri && url.startsWith(postLogoutRedirectUri)) {
      window.location.replace('/')
    }
  })
}
