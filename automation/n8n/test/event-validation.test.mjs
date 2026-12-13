// Unit tests of the logic embedded in the workflow Code nodes. Run: node --test automation/n8n/test
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { test } from 'node:test'

const require = createRequire(import.meta.url)
const { evaluateDelivery } = require('../src/event-validation.js')
const { responseForValidation, responseForClaim } = require('../src/responses.js')

const NOW = Date.parse('2026-12-12T10:00:00Z')
const EVENT = '30000000-0000-4000-8000-000000000001'
const REPORT = '10000000-0000-4000-8000-000000000001'

function delivery(overrides = {}, payload = {}) {
  const body = {
    eventId: EVENT, aggregateId: REPORT, eventType: 'ReportCreated', occurredAt: '2026-12-12T09:59:00Z',
    ...overrides,
    payload: { reportId: REPORT, schemaVersion: 2, type: 'LOST', species: 'DOG', ...payload },
  }
  const claims = {
    iss: 'huellamap-reports', aud: 'huellamap-n8n', iat: NOW / 1000, exp: NOW / 1000 + 300,
    eventId: body.eventId, bodySha256: 'hash',
  }
  return { body, claims, bodySha256: 'hash', nowMs: NOW }
}

test('accepts canonical v2 and historical v1 events and normalizes identifiers', () => {
  const v2 = evaluateDelivery(delivery())
  assert.equal(v2.outcome, 'ACCEPT')
  assert.deepEqual(v2.event, {
    eventId: EVENT, aggregateId: REPORT, reportId: REPORT, eventType: 'ReportCreated', schemaVersion: 2,
    occurredAt: '2026-12-12T09:59:00.000Z', reportType: 'LOST', species: 'DOG', reason: null, status: null,
  })
  const v1 = evaluateDelivery(delivery({ eventId: EVENT.toUpperCase() }, { schemaVersion: 1 }))
  assert.equal(v1.outcome, 'ACCEPT')
  assert.equal(v1.event.eventId, EVENT)
})

test('uses closureReason for canonical closures and reason for historical closures', () => {
  const v2 = evaluateDelivery(delivery({ eventType: 'ReportClosed' },
    { reason: 'ADOPTED', closureReason: 'ADOPTED', status: 'CLOSED' }))
  assert.equal(v2.event.reason, 'ADOPTED')
  const v1 = evaluateDelivery(delivery({ eventType: 'ReportClosed' }, { schemaVersion: 1, reason: 'REMOVED' }))
  assert.equal(v1.event.reason, 'REMOVED')
  const conflicting = evaluateDelivery(delivery({ eventType: 'ReportClosed' }, { reason: 'ADOPTED', closureReason: 'EXPIRED' }))
  assert.equal(conflicting.error, 'conflicting_closure_reason')
})

test('binds the verified token to the body hash, event, issuer, audience and lifetime', () => {
  const cases = [
    [(d) => { d.bodySha256 = 'other' }, 'body_signature_mismatch'],
    [(d) => { d.claims.eventId = '30000000-0000-4000-8000-000000000999' }, 'token_event_mismatch'],
    [(d) => { d.claims.aud = 'someone-else' }, 'invalid_token_claims'],
    [(d) => { d.claims.iss = 'someone-else' }, 'invalid_token_claims'],
    [(d) => { d.claims.exp = d.claims.iat + 3600 }, 'invalid_token_claims'],
    [(d) => { d.claims.iat = NOW / 1000 + 3600; d.claims.exp = d.claims.iat + 60 }, 'invalid_token_claims'],
    [(d) => { d.claims = undefined }, 'invalid_token_claims'],
  ]
  for (const [mutate, error] of cases) {
    const input = delivery()
    mutate(input)
    const result = evaluateDelivery(input)
    assert.equal(result.httpStatus, 401, error)
    assert.equal(result.error, error)
  }
})

test('rejects malformed envelopes and payloads with 400', () => {
  const cases = [
    [delivery({ eventId: 'not-a-uuid' }), 'invalid_event_id'],
    [delivery({ aggregateId: 'x' }), 'invalid_aggregate_id'],
    [delivery({ occurredAt: 'yesterday' }), 'invalid_occurred_at'],
    [delivery({ occurredAt: '2026-12-12T11:00:00Z' }), 'occurred_in_future'],
    [delivery({ publisherId: REPORT }), 'unexpected_envelope_field'],
    [delivery({}, { description: 'texto privado' }), 'unexpected_payload_field'],
    [delivery({}, { latitude: -0.18 }), 'unexpected_payload_field'],
    [delivery({}, { reportId: '10000000-0000-4000-8000-000000000999' }), 'report_identity_mismatch'],
    [delivery({}, { schemaVersion: undefined }), 'missing_schema_version'],
    [delivery({}, { type: 'lost' }), 'invalid_type'],
    [delivery({}, { status: 'ARCHIVED' }), 'invalid_status'],
    [delivery({ eventType: 'ReportClosed' }, { reason: 'GONE' }), 'invalid_reason'],
    [delivery({ eventType: 'ReportClosed' }), 'missing_closure_reason'],
  ]
  for (const [input, error] of cases) {
    if (input.body.payload.schemaVersion === undefined) delete input.body.payload.schemaVersion
    input.claims.eventId = typeof input.body.eventId === 'string' ? input.body.eventId : EVENT
    const result = evaluateDelivery(input)
    assert.equal(result.outcome, 'REJECT', error)
    assert.equal(result.httpStatus, 400, error)
    assert.equal(result.error, error)
  }
})

test('rejects unsupported schema versions and event types with 422', () => {
  for (const version of [0, 3, '2', 2.5, null]) {
    assert.equal(evaluateDelivery(delivery({}, { schemaVersion: version })).error, 'unsupported_schema_version')
  }
  assert.equal(evaluateDelivery(delivery({ eventType: 'ReportArchived' })).httpStatus, 422)
})

test('excludes snapshots before any business routing', () => {
  const result = evaluateDelivery(delivery({ eventType: 'ReportSnapshot' }))
  assert.deepEqual(result, { outcome: 'IGNORE', httpStatus: 202, reason: 'SNAPSHOT_EXCLUDED', eventId: EVENT })
  assert.deepEqual(responseForValidation(result), {
    httpStatus: 202, body: { accepted: true, duplicate: false, eventId: EVENT, skipped: 'SNAPSHOT_EXCLUDED' },
  })
})

test('never echoes rejected request content', () => {
  const result = evaluateDelivery(delivery({}, { description: 'dato-sensible' }))
  assert.equal(JSON.stringify(responseForValidation(result)).includes('dato-sensible'), false)
})

test('maps claim decisions to durable and retryable responses', () => {
  assert.equal(responseForClaim('DUPLICATE', EVENT, 'Resumen').httpStatus, 200)
  assert.equal(responseForClaim('DUPLICATE', EVENT, 'Resumen').body.summary, 'Resumen')
  assert.equal(responseForClaim('SKIPPED', EVENT, 'STALE').body.skipped, 'STALE')
  assert.equal(responseForClaim('IN_PROGRESS', EVENT).httpStatus, 409)
  assert.equal(responseForClaim('CONFLICT', EVENT).httpStatus, 422)
  assert.equal(responseForClaim('SOMETHING', EVENT).httpStatus, 500)
  for (const decision of ['DUPLICATE', 'SKIPPED']) {
    assert.equal(responseForClaim(decision, EVENT).body.accepted, true)
    assert.equal(responseForClaim(decision, EVENT).body.eventId, EVENT)
  }
})
