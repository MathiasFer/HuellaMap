'use strict';
// Validation of one HuellaMap report webhook delivery. The code between the markers is embedded
// verbatim into the "Validar evento" Code node by build-workflow.mjs and unit-tested with node:test.
// It must stay dependency-free and must never echo request values other than identifiers.

// @n8n-embed-begin
const HM_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const HM_TOKEN = /^[A-Z][A-Z_]{0,31}$/;
const HM_ISO_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})$/;
const HM_ENVELOPE_FIELDS = ['eventId', 'aggregateId', 'eventType', 'occurredAt', 'payload'];
const HM_PAYLOAD_FIELDS = ['reportId', 'schemaVersion', 'type', 'species', 'reason', 'status', 'closureReason'];
const HM_EVENT_TYPES = ['ReportCreated', 'ReportUpdated', 'ReportClosed'];
const HM_STATUSES = ['PUBLISHED', 'CLOSED', 'REMOVED'];
const HM_REASONS = ['REUNITED', 'ADOPTED', 'EXPIRED', 'REMOVED'];
const HM_ISSUER = 'huellamap-reports';
const HM_AUDIENCE = 'huellamap-n8n';
const HM_MAX_TOKEN_LIFETIME_SECONDS = 600;
const HM_MAX_FUTURE_SKEW_MS = 5 * 60 * 1000;

function hmReject(httpStatus, error, eventId) {
  return { outcome: 'REJECT', httpStatus, error, eventId: eventId || null };
}

function hmIsObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/**
 * @param {object} input
 * @param {unknown} input.body        parsed JSON body
 * @param {unknown} input.claims      JWT claims already verified (signature and exp) by n8n
 * @param {string}  input.bodySha256  base64url SHA-256 of the raw request body
 * @param {number}  input.nowMs       current time in epoch milliseconds
 */
function evaluateDelivery({ body, claims, bodySha256, nowMs }) {
  // 1. Bind the natively verified token to this exact body and event.
  if (!hmIsObject(claims) || claims.iss !== HM_ISSUER || claims.aud !== HM_AUDIENCE
      || typeof claims.eventId !== 'string' || typeof claims.bodySha256 !== 'string'
      || !Number.isInteger(claims.iat) || !Number.isInteger(claims.exp)
      || claims.exp - claims.iat > HM_MAX_TOKEN_LIFETIME_SECONDS
      || claims.iat * 1000 > nowMs + HM_MAX_FUTURE_SKEW_MS) {
    return hmReject(401, 'invalid_token_claims');
  }
  if (claims.bodySha256 !== bodySha256) {
    return hmReject(401, 'body_signature_mismatch');
  }
  if (!hmIsObject(body)) {
    return hmReject(400, 'invalid_envelope');
  }
  if (typeof body.eventId !== 'string' || !HM_UUID.test(body.eventId)) {
    return hmReject(400, 'invalid_event_id');
  }
  const eventId = body.eventId.toLowerCase();
  if (claims.eventId.toLowerCase() !== eventId) {
    return hmReject(401, 'token_event_mismatch', eventId);
  }

  // 2. Envelope shape.
  if (Object.keys(body).some((key) => !HM_ENVELOPE_FIELDS.includes(key))) {
    return hmReject(400, 'unexpected_envelope_field', eventId);
  }
  if (typeof body.aggregateId !== 'string' || !HM_UUID.test(body.aggregateId)) {
    return hmReject(400, 'invalid_aggregate_id', eventId);
  }
  const aggregateId = body.aggregateId.toLowerCase();
  if (typeof body.occurredAt !== 'string' || !HM_ISO_INSTANT.test(body.occurredAt)
      || Number.isNaN(Date.parse(body.occurredAt))) {
    return hmReject(400, 'invalid_occurred_at', eventId);
  }
  const occurredAtMs = Date.parse(body.occurredAt);
  if (occurredAtMs > nowMs + HM_MAX_FUTURE_SKEW_MS) {
    return hmReject(400, 'occurred_in_future', eventId);
  }
  if (typeof body.eventType !== 'string' || body.eventType.length === 0 || body.eventType.length > 40) {
    return hmReject(400, 'invalid_event_type', eventId);
  }

  // 3. Payload shape and versioning.
  const payload = body.payload;
  if (!hmIsObject(payload)) {
    return hmReject(400, 'invalid_payload', eventId);
  }
  if (Object.keys(payload).some((key) => !HM_PAYLOAD_FIELDS.includes(key))) {
    return hmReject(400, 'unexpected_payload_field', eventId);
  }
  if (typeof payload.reportId !== 'string' || payload.reportId.toLowerCase() !== aggregateId) {
    return hmReject(400, 'report_identity_mismatch', eventId);
  }
  if (payload.schemaVersion === undefined) {
    return hmReject(400, 'missing_schema_version', eventId);
  }
  if (payload.schemaVersion !== 1 && payload.schemaVersion !== 2) {
    return hmReject(422, 'unsupported_schema_version', eventId);
  }

  // 4. Event routing eligibility.
  if (body.eventType === 'ReportSnapshot') {
    // Snapshots reconcile projections. They never trigger automation.
    return { outcome: 'IGNORE', httpStatus: 202, reason: 'SNAPSHOT_EXCLUDED', eventId };
  }
  if (!HM_EVENT_TYPES.includes(body.eventType)) {
    return hmReject(422, 'unsupported_event_type', eventId);
  }

  // 5. Field values.
  for (const field of ['type', 'species']) {
    if (payload[field] !== undefined && (typeof payload[field] !== 'string' || !HM_TOKEN.test(payload[field]))) {
      return hmReject(400, 'invalid_' + field, eventId);
    }
  }
  if (payload.status !== undefined && !HM_STATUSES.includes(payload.status)) {
    return hmReject(400, 'invalid_status', eventId);
  }
  for (const field of ['reason', 'closureReason']) {
    if (payload[field] !== undefined && !HM_REASONS.includes(payload[field])) {
      return hmReject(400, 'invalid_' + field, eventId);
    }
  }
  if (payload.reason !== undefined && payload.closureReason !== undefined
      && payload.reason !== payload.closureReason) {
    return hmReject(400, 'conflicting_closure_reason', eventId);
  }
  const reason = payload.closureReason !== undefined ? payload.closureReason : payload.reason;
  if (body.eventType === 'ReportClosed' && reason === undefined) {
    return hmReject(400, 'missing_closure_reason', eventId);
  }

  return {
    outcome: 'ACCEPT',
    httpStatus: null,
    eventId,
    event: {
      eventId,
      aggregateId,
      reportId: aggregateId,
      eventType: body.eventType,
      schemaVersion: payload.schemaVersion,
      occurredAt: new Date(occurredAtMs).toISOString(),
      reportType: payload.type === undefined ? null : payload.type,
      species: payload.species === undefined ? null : payload.species,
      reason: reason === undefined ? null : reason,
      status: payload.status === undefined ? null : payload.status,
    },
  };
}
// @n8n-embed-end

module.exports = { evaluateDelivery };
