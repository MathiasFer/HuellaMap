// Unit tests of the Windows shell routing rules (node --test).
'use strict'

const assert = require('node:assert/strict')
const { test } = require('node:test')
const { externalTarget, loopbackPage, upstreamUrl } = require('../src/routing.cjs')

const config = {
  apiOrigin: 'https://qa.huellamap.dynv6.net',
  issuer: 'https://qa.huellamap.dynv6.net/auth/realms/huellamap',
  searchBaseUrl: '',
  analyticsBaseUrl: 'https://gateway.example/pilot/',
}
const app = (path) => new URL(`app://huellamap${path}`)

test('forwards API routes to the configured HTTPS origins', () => {
  assert.equal(upstreamUrl(config, app('/api/reports?page=0&size=20')), 'https://qa.huellamap.dynv6.net/api/reports?page=0&size=20')
  assert.equal(upstreamUrl(config, app('/api/search/reports?q=perro&type=LOST&type=FOUND')),
    'https://qa.huellamap.dynv6.net/api/search/reports?q=perro&type=LOST&type=FOUND')
  assert.equal(upstreamUrl(config, app('/api/analytics/reports/dashboard?granularity=WEEK')),
    'https://gateway.example/pilot/api/analytics/reports/dashboard?granularity=WEEK')
  assert.equal(upstreamUrl(config, app('/api/map/density?zoom=12')), 'https://qa.huellamap.dynv6.net/api/map/density?zoom=12')
  assert.equal(upstreamUrl({ ...config, mapBaseUrl: 'https://gateway.example/pilot' }, app('/api/map/reports?zoom=12')),
    'https://gateway.example/pilot/api/map/reports?zoom=12')
})

test('forwards the organization routes, also without a final slash', () => {
  const other = { ...config, organizationBaseUrl: 'https://gateway.example/pilot' }
  assert.equal(upstreamUrl(config, app('/api/organizations')), 'https://qa.huellamap.dynv6.net/api/organizations')
  assert.equal(upstreamUrl(other, app('/api/organizations')), 'https://gateway.example/pilot/api/organizations')
  assert.equal(upstreamUrl(other, app('/api/organizations/mine')), 'https://gateway.example/pilot/api/organizations/mine')
  assert.equal(upstreamUrl(other, app('/api/organizationsx')), 'https://qa.huellamap.dynv6.net/api/organizationsx')
  assert.equal(upstreamUrl(config, app('/organizations/mine')), null)
})

test('keeps the Map page inside the bundled UI', () => {
  assert.equal(upstreamUrl(config, app('/map?zoom=12')), null)
})

test('forwards only discovery and back-channel Keycloak endpoints', () => {
  const realm = '/auth/realms/huellamap'
  assert.equal(upstreamUrl(config, app(`${realm}/.well-known/openid-configuration`)),
    `https://qa.huellamap.dynv6.net${realm}/.well-known/openid-configuration`)
  for (const endpoint of ['token', 'certs', 'userinfo', 'revoke']) {
    assert.ok(upstreamUrl(config, app(`${realm}/protocol/openid-connect/${endpoint}`)))
  }
  assert.equal(upstreamUrl(config, app(`${realm}/protocol/openid-connect/auth?client_id=x`)), null)
  assert.equal(upstreamUrl(config, app(`${realm}/account/`)), null)
  assert.equal(upstreamUrl(config, app('/auth/realms/master/protocol/openid-connect/token')), null)
  assert.equal(upstreamUrl(config, app('/admin/')), null)
})

test('serves everything else from the bundled UI', () => {
  assert.equal(upstreamUrl(config, app('/')), null)
  assert.equal(upstreamUrl(config, app('/reports?q=gato')), null)
  assert.equal(upstreamUrl(config, app('/assets/index.js')), null)
})

test('opens only HTTPS URLs outside the app, marking identity pages', () => {
  assert.equal(externalTarget(config, `${config.issuer}/protocol/openid-connect/auth?client_id=huellamap-desktop`), 'identity')
  assert.equal(externalTarget(config, `${config.issuer}/account/`), 'identity')
  assert.equal(externalTarget(config, 'https://www.openstreetmap.org/copyright'), 'link')
  assert.equal(externalTarget(config, 'https://qa.huellamap.dynv6.net/auth/realms/huellamap-evil/x'), 'link')
  assert.equal(externalTarget(config, 'http://example.com/'), null)
  assert.equal(externalTarget(config, 'file:///C:/Windows/system32/calc.exe'), null)
  assert.equal(externalTarget(config, 'javascript:alert(1)'), null)
  assert.equal(externalTarget(config, 'not a url'), null)
})

test('loopback pages are Spanish and static', () => {
  assert.match(loopbackPage(true), /Inicio de sesión recibido/)
  assert.match(loopbackPage(false), /Sesión cerrada/)
  assert.doesNotMatch(loopbackPage(true), /<script/i)
})
