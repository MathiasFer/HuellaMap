// Pure routing rules of the Windows shell, kept apart from Electron so they can be unit tested.
'use strict'

const BACK_CHANNEL = /^\/protocol\/openid-connect\/(token|certs|userinfo|revoke)$/
const DISCOVERY = '/.well-known/openid-configuration'

function joinUrl(base, pathname, search) {
  return `${base.replace(/\/+$/, '')}${pathname}${search}`
}

/**
 * Upstream HTTPS URL for a request to app://huellamap, or null when the path is part of the
 * bundled UI. Only API routes and the Keycloak discovery and back-channel endpoints are forwarded;
 * login pages and the account console always open in the system browser instead.
 */
function upstreamUrl(config, url) {
  const { pathname, search } = url
  if (pathname.startsWith('/api/search/')) return joinUrl(config.searchBaseUrl || config.apiOrigin, pathname, search)
  if (pathname.startsWith('/api/analytics/')) return joinUrl(config.analyticsBaseUrl || config.apiOrigin, pathname, search)
  if (pathname.startsWith('/api/map/')) return joinUrl(config.mapBaseUrl || config.apiOrigin, pathname, search)
  if (pathname === '/api/organizations' || pathname.startsWith('/api/organizations/')) {
    return joinUrl(config.organizationBaseUrl || config.apiOrigin, pathname, search)
  }
  if (pathname.startsWith('/api/')) return joinUrl(config.apiOrigin, pathname, search)
  const realmPath = new URL(config.issuer).pathname.replace(/\/+$/, '')
  if (pathname.startsWith(`${realmPath}/`)) {
    const rest = pathname.slice(realmPath.length)
    if (rest === DISCOVERY || BACK_CHANNEL.test(rest)) return joinUrl(new URL(config.issuer).origin, pathname, search)
  }
  return null
}

/**
 * Whether a URL may leave the app for the system browser: 'identity' for the realm (sign-in,
 * sign-out, account console), 'link' for any other HTTPS page, or null to drop it.
 */
function externalTarget(config, rawUrl) {
  let url
  try {
    url = new URL(rawUrl)
  } catch {
    return null
  }
  if (url.protocol !== 'https:') return null
  const issuer = config.issuer.replace(/\/+$/, '')
  if (url.href === issuer || url.href.startsWith(`${issuer}/`)) return 'identity'
  return 'link'
}

/** Spanish page shown in the browser tab after the loopback redirect. */
function loopbackPage(signIn) {
  const message = signIn
    ? 'Inicio de sesión recibido. Ya puedes volver a HuellaMap.'
    : 'Sesión cerrada. Ya puedes volver a HuellaMap.'
  return `<!doctype html><html lang="es"><head><meta charset="utf-8"><title>HuellaMap</title></head>`
    + `<body style="font-family:system-ui,sans-serif;padding:40px;color:#1f2a22"><h1>HuellaMap</h1><p>${message}</p>`
    + '<p>Puedes cerrar esta pestaña.</p></body></html>'
}

module.exports = { externalTarget, loopbackPage, upstreamUrl }
