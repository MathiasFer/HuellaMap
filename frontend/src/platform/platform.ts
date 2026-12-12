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
