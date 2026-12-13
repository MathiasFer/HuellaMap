'use strict';
// HTTP responses of the webhook for every outcome that does not run the business action.
// Embedded into the "Preparar respuesta" Code node by build-workflow.mjs.
// A 2xx always means that the outcome for this eventId is durable; Reports only then marks the
// event as processed. Non-2xx statuses are classified by Reports (see N8nDeliveryException).

// @n8n-embed-begin
function responseForValidation(result) {
  if (result.outcome === 'IGNORE') {
    return { httpStatus: 202, body: { accepted: true, duplicate: false, eventId: result.eventId, skipped: result.reason } };
  }
  return { httpStatus: result.httpStatus, body: { accepted: false, eventId: result.eventId, error: result.error } };
}

function responseForClaim(decision, eventId, message) {
  switch (decision) {
    case 'DUPLICATE':
      return { httpStatus: 200, body: { accepted: true, duplicate: true, eventId, summary: message || null } };
    case 'SKIPPED':
      return { httpStatus: 202, body: { accepted: true, duplicate: false, eventId, skipped: message || 'SKIPPED' } };
    case 'IN_PROGRESS':
      return { httpStatus: 409, body: { accepted: false, eventId, error: 'event_in_progress' } };
    case 'CONFLICT':
      return { httpStatus: 422, body: { accepted: false, eventId, error: 'event_identity_conflict' } };
    default:
      return { httpStatus: 500, body: { accepted: false, eventId, error: 'unexpected_claim_decision' } };
  }
}
// @n8n-embed-end

module.exports = { responseForValidation, responseForClaim };
