// HuellaMap for Windows: an Electron shell around the same web build used in the browser.
//
// - The UI is served from app://huellamap, never from a remote origin.
// - Only /api/* and the Keycloak back-channel endpoints are forwarded, over HTTPS, by Chromium's
//   network stack (net.fetch). Certificate validation is never overridden.
// - Sign-in uses the system browser and the loopback redirect registered for the huellamap-desktop
//   Keycloak client (RFC 8252, Authorization Code + PKCE). The app never sees the password.
'use strict'

const { app, BrowserWindow, Menu, net, protocol, session, shell } = require('electron')
const fs = require('node:fs')
const http = require('node:http')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { externalTarget, loopbackPage, upstreamUrl } = require('./routing.cjs')

const APP_HOST = 'huellamap'
const APP_ORIGIN = `app://${APP_HOST}`
const buildDir = path.join(__dirname, '..', 'build')
const webRoot = path.join(buildDir, 'web')
const config = JSON.parse(fs.readFileSync(path.join(buildDir, 'runtime-config.json'), 'utf8'))
// Test hook for automated runs: print identity URLs instead of opening a real browser.
const captureExternal = process.env.HUELLAMAP_CAPTURE_EXTERNAL_URLS === '1'

protocol.registerSchemesAsPrivileged([
  { scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true } },
])

let mainWindow = null
let loopbackServer = null
let loopbackTimer = null

const FORWARDED_REQUEST_HEADERS = ['accept', 'accept-language', 'authorization', 'cache-control', 'content-type', 'if-none-match']
const DROPPED_RESPONSE_HEADERS = ['set-cookie', 'content-encoding', 'content-length', 'transfer-encoding']

async function forward(request, target) {
  const headers = new Headers()
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name)
    if (value) headers.set(name, value)
  }
  const hasBody = !['GET', 'HEAD'].includes(request.method)
  const upstream = await net.fetch(target, {
    method: request.method,
    headers,
    body: hasBody ? request.body : undefined,
    duplex: hasBody ? 'half' : undefined,
    redirect: 'manual',
    bypassCustomProtocolHandlers: true,
  })
  const responseHeaders = new Headers(upstream.headers)
  for (const name of DROPPED_RESPONSE_HEADERS) responseHeaders.delete(name)
  return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers: responseHeaders })
}

const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https:",
  "connect-src 'self'",
  "font-src 'self' data:",
  "object-src 'none'",
  "frame-src 'none'",
  "base-uri 'self'",
  "form-action 'none'",
].join('; ')

async function serveStatic(pathname) {
  let file = path.normalize(path.join(webRoot, decodeURIComponent(pathname)))
  if (!file.startsWith(webRoot)) return new Response('Not found', { status: 404 })
  if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(webRoot, 'index.html')
  const response = await net.fetch(pathToFileURL(file).toString(), { bypassCustomProtocolHandlers: true })
  const headers = new Headers(response.headers)
  if (file.endsWith('.html')) headers.set('Content-Security-Policy', CONTENT_SECURITY_POLICY)
  return new Response(response.body, { status: 200, headers })
}

async function handleAppRequest(request) {
  const url = new URL(request.url)
  if (url.host !== APP_HOST) return new Response('Not found', { status: 404 })
  const target = upstreamUrl(config, url)
  if (target) {
    try {
      return await forward(request, target)
    } catch {
      // TLS failures and unreachable hosts surface as a gateway error, never as a bypass.
      return new Response(JSON.stringify({ title: 'Bad Gateway' }), { status: 502, headers: { 'content-type': 'application/problem+json' } })
    }
  }
  if (request.method !== 'GET') return new Response('Method not allowed', { status: 405 })
  return serveStatic(url.pathname)
}

function stopLoopback() {
  clearTimeout(loopbackTimer)
  loopbackTimer = null
  if (loopbackServer) {
    loopbackServer.close()
    loopbackServer = null
  }
}

function showMainWindow() {
  if (!mainWindow) return
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
}

/** Listens on the registered loopback redirect only while a browser sign-in or sign-out is open. */
function startLoopback() {
  clearTimeout(loopbackTimer)
  loopbackTimer = setTimeout(stopLoopback, 10 * 60 * 1000)
  if (loopbackServer) return
  loopbackServer = http.createServer((request, response) => {
    const url = new URL(request.url, `http://127.0.0.1:${config.loopbackPort}`)
    const route = url.pathname === '/oauth/callback' ? `/oidc/callback${url.search}`
      : url.pathname === '/oauth/logout' ? '/'
        : null
    if (request.method !== 'GET' || !route) {
      response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' }).end('No encontrado')
      return
    }
    response.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'referrer-policy': 'no-referrer' })
    response.end(loopbackPage(url.pathname === '/oauth/callback'))
    stopLoopback()
    if (mainWindow) {
      void mainWindow.loadURL(`${APP_ORIGIN}${route}`)
      showMainWindow()
    }
  })
  loopbackServer.on('error', () => {
    loopbackServer = null
    if (mainWindow) void mainWindow.loadURL(`${APP_ORIGIN}/login?error=loopback`)
  })
  loopbackServer.listen(config.loopbackPort, '127.0.0.1')
}

function openExternal(url) {
  const kind = externalTarget(config, url)
  if (!kind) return
  if (kind === 'identity') startLoopback()
  if (captureExternal) {
    process.stdout.write(`HUELLAMAP_EXTERNAL_URL ${url}\n`)
    return
  }
  void shell.openExternal(url)
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 360,
    minHeight: 600,
    title: 'HuellaMap',
    backgroundColor: '#fffef9',
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      spellcheck: false,
    },
  })
  mainWindow.once('ready-to-show', () => mainWindow.show())
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url.startsWith(`${APP_ORIGIN}/`)) return
    event.preventDefault()
    openExternal(url)
  })
  mainWindow.on('closed', () => {
    mainWindow = null
  })
  void mainWindow.loadURL(`${APP_ORIGIN}/`)
}

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', showMainWindow)
  app.whenReady().then(() => {
    Menu.setApplicationMenu(null)
    protocol.handle('app', handleAppRequest)
    // Location for the report form is the only permission, and only for the app itself.
    session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
      callback(permission === 'geolocation' && (details.requestingUrl || '').startsWith(`${APP_ORIGIN}/`))
    })
    session.defaultSession.setPermissionCheckHandler((webContents, permission, origin) =>
      permission === 'geolocation' && origin === APP_ORIGIN)
    createWindow()
  })
  app.on('window-all-closed', () => {
    stopLoopback()
    app.quit()
  })
}
