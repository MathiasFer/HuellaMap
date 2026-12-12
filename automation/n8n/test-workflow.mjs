// Black-box integration test of the versioned workflow against a real n8n and PostgreSQL.
//
// By default it provisions an isolated stack (compose.test.yaml, project huellamap-n8n-test,
// loopback port 5690) with freshly generated disposable secrets, runs every scenario and removes
// the stack and its volumes. Use --keep to leave it running. No external notification is sent:
// the only side effect is the automation.notification table of the disposable database.
//
//   node automation/n8n/test-workflow.mjs [--keep]
import { spawnSync } from 'node:child_process'
import { createHash, createHmac, randomBytes, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url))
const workflowPath = fileURLToPath(new URL('./huellamap-report-webhook.json', import.meta.url))
const keep = process.argv.includes('--keep')
const random = (bytes) => randomBytes(bytes).toString('base64url')

const env = {
  N8N_COMPOSE_FILE: 'automation/n8n/compose.test.yaml',
  N8N_COMPOSE_PROJECT: process.env.N8N_COMPOSE_PROJECT || 'huellamap-n8n-test',
  N8N_TEST_PORT: process.env.N8N_TEST_PORT || '5690',
  N8N_ENCRYPTION_KEY: process.env.N8N_ENCRYPTION_KEY || random(32),
  N8N_DB_ADMIN_PASSWORD: process.env.N8N_DB_ADMIN_PASSWORD || random(24),
  N8N_DB_PASSWORD: process.env.N8N_DB_PASSWORD || random(24),
  N8N_AUTOMATION_DB_PASSWORD: process.env.N8N_AUTOMATION_DB_PASSWORD || random(24),
  N8N_WEBHOOK_SECRET: process.env.N8N_WEBHOOK_SECRET || random(48),
}
env.LOCAL_N8N_PORT = env.N8N_TEST_PORT
const childEnv = { ...process.env, ...env }
const compose = ['compose', '--profile', 'automation', '-f', env.N8N_COMPOSE_FILE, '-p', env.N8N_COMPOSE_PROJECT]
const url = `http://127.0.0.1:${env.N8N_TEST_PORT}/webhook/huellamap-report`

let failures = 0
let passed = 0
function check(condition, message) {
  if (condition) {
    passed++
  } else {
    failures++
    console.error(`  FAIL: ${message}`)
  }
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { cwd: root, env: childEnv, encoding: 'utf8', ...options })
  if (result.error) throw result.error
  if (result.status !== 0 && !options.allowFailure) {
    throw new Error(`${command} ${args.slice(0, 6).join(' ')} failed: ${(result.stderr || '').slice(-500)}`)
  }
  return result
}

function sql(query) {
  return run('docker', [...compose, 'exec', '-T', 'n8n-db', 'psql', '-At', '-v', 'ON_ERROR_STOP=1',
    '-U', 'n8n_admin', '-d', 'n8n', '-c', query]).stdout.trim()
}

const b64 = (value) => Buffer.from(value).toString('base64url')
function token(body, { secret = env.N8N_WEBHOOK_SECRET, eventId, iat, exp, bodyHash, extra = {} } = {}) {
  const now = Math.floor(Date.now() / 1000)
  const claims = {
    iss: 'huellamap-reports', aud: 'huellamap-n8n', iat: iat ?? now, exp: exp ?? now + 300,
    eventId: eventId ?? JSON.parse(body).eventId,
    bodySha256: bodyHash ?? createHash('sha256').update(body).digest('base64url'),
    ...extra,
  }
  const unsigned = `${b64(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))}.${b64(JSON.stringify(claims))}`
  return `${unsigned}.${createHmac('sha256', secret).update(unsigned).digest('base64url')}`
}

async function post(body, { auth, contentType = 'application/json' } = {}) {
  const text = typeof body === 'string' ? body : JSON.stringify(body)
  const headers = { 'Content-Type': contentType }
  const bearer = auth === undefined ? token(text) : auth
  if (bearer) headers.Authorization = `Bearer ${bearer}`
  const response = await fetch(url, { method: 'POST', headers, body: text })
  const raw = await response.text()
  let json = null
  try { json = JSON.parse(raw) } catch { /* non-JSON error body */ }
  return { status: response.status, json, raw }
}

function event(eventType = 'ReportCreated', payload = {}, overrides = {}) {
  const reportId = overrides.aggregateId ?? randomUUID()
  return {
    eventId: randomUUID(),
    aggregateId: reportId,
    eventType,
    occurredAt: new Date().toISOString(),
    ...overrides,
    payload: { reportId, schemaVersion: 2, ...payload },
  }
}

const notifications = (eventId) => Number(sql(`SELECT count(*) FROM automation.notification WHERE event_id = '${eventId}'`))
const receipt = (eventId) => sql(`SELECT status || ':' || attempts || ':' || coalesce(outcome, '') FROM automation.event_receipt WHERE event_id = '${eventId}'`)
const executions = () => Number(sql(
  "SELECT coalesce(sum(count), 0) FROM workflow_statistics WHERE \"workflowId\" = 'huellamap-report-automation'") || 0)

async function waitForWebhook(timeoutMs = 120_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { method: 'POST', body: '{}', headers: { 'Content-Type': 'application/json' } })
      if (response.status === 401) return
    } catch { /* restarting */ }
    await new Promise((resolve) => setTimeout(resolve, 1000))
  }
  throw new Error('n8n webhook did not come back after restart')
}

async function scenario(name, body) {
  console.log(`- ${name}`)
  try {
    await body()
  } catch (error) {
    failures++
    console.error(`  FAIL: ${name} threw ${error.message}`)
  }
}

try {
  console.log(`Provisioning isolated stack ${env.N8N_COMPOSE_PROJECT} on 127.0.0.1:${env.N8N_TEST_PORT}...`)
  run('node', ['automation/n8n/import-workflow.mjs'], { stdio: ['ignore', 'ignore', 'inherit'] })

  const first = event('ReportCreated', { schemaVersion: 1, type: 'LOST', species: 'DOG' })
  await scenario('valid v1 event creates exactly one notification', async () => {
    const response = await post(first)
    check(response.status === 202, `v1 status ${response.status} ${response.raw}`)
    check(response.json?.accepted === true && response.json?.duplicate === false, 'v1 accepted')
    check(/perdida.*perro/.test(response.json?.summary ?? ''), `v1 Spanish summary: ${response.json?.summary}`)
    check(notifications(first.eventId) === 1, 'v1 one notification')
    check(receipt(first.eventId) === 'COMPLETED:1:internal-summary', `v1 receipt ${receipt(first.eventId)}`)
  })

  await scenario('valid v2 events are routed by event and report type', async () => {
    const cases = [
      [event('ReportCreated', { type: 'FOUND', species: 'CAT', status: 'PUBLISHED' }), /encontrada.*gato/, 'FOUND_CREATED'],
      [event('ReportCreated', { type: 'SIGHTED', species: 'OTHER' }), /avistamiento/, 'SIGHTED_CREATED'],
      [event('ReportCreated', { type: 'ADOPTION', species: 'DOG' }), /adopción.*perro/, 'ADOPTION_CREATED'],
      [event('ReportCreated', { type: 'EXOTIC', species: 'DOG' }), /revisión manual/, 'MANUAL_REVIEW'],
      [event('ReportUpdated', { type: 'LOST', species: 'DOG', status: 'PUBLISHED' }), /actualizado/, 'REPORT_UPDATED'],
      [event('ReportClosed', { type: 'LOST', species: 'DOG', reason: 'REUNITED', status: 'CLOSED', closureReason: 'REUNITED' }),
        /cerró: reunido con su familia/, 'REPORT_CLOSED'],
      [event('ReportClosed', { schemaVersion: 1, type: 'LOST', reason: 'ADOPTED' }), /cerró: adoptado/, 'REPORT_CLOSED'],
    ]
    for (const [body, summary, kind] of cases) {
      const response = await post(body)
      check(response.status === 202 && summary.test(response.json?.summary ?? ''),
        `${body.eventType}/${body.payload.type}: ${response.status} ${response.json?.summary}`)
      check(sql(`SELECT kind FROM automation.notification WHERE event_id = '${body.eventId}'`) === kind,
        `${body.eventType}/${body.payload.type} kind ${kind}`)
    }
  })

  await scenario('duplicate delivery returns the stored result without a second effect', async () => {
    const response = await post(first)
    check(response.status === 200 && response.json?.duplicate === true, `duplicate status ${response.status}`)
    check(/perdida/.test(response.json?.summary ?? ''), 'duplicate returns the original summary')
    check(notifications(first.eventId) === 1, 'duplicate keeps one notification')
  })

  await scenario('concurrent duplicate deliveries produce one effect', async () => {
    const body = event('ReportCreated', { type: 'LOST', species: 'CAT' })
    const responses = await Promise.all(Array.from({ length: 12 }, () => post(body)))
    const statuses = responses.map((response) => response.status)
    check(statuses.filter((status) => status === 202).length === 1, `exactly one 202: ${statuses}`)
    check(statuses.every((status) => [200, 202, 409].includes(status)), `only 200/202/409: ${statuses}`)
    check(notifications(body.eventId) === 1, 'concurrent duplicates keep one notification')
    const retry = await post(body)
    check(retry.status === 200 && retry.json?.duplicate === true, 'retry after the race is a duplicate')
  })

  await scenario('unsupported schema version and event type are rejected', async () => {
    const v3 = event('ReportCreated', { schemaVersion: 3, type: 'LOST' })
    const v3Response = await post(v3)
    check(v3Response.status === 422 && v3Response.json?.error === 'unsupported_schema_version', `v3 ${v3Response.raw}`)
    const archived = event('ReportArchived', { type: 'LOST' })
    const archivedResponse = await post(archived)
    check(archivedResponse.status === 422 && archivedResponse.json?.error === 'unsupported_event_type',
      `unknown type ${archivedResponse.raw}`)
    check(receipt(v3.eventId) === '' && receipt(archived.eventId) === '', 'rejected events leave no receipt')
  })

  await scenario('invalid payloads are rejected without effects', async () => {
    const missingVersion = event('ReportCreated', { type: 'LOST' })
    delete missingVersion.payload.schemaVersion
    const leaked = event('ReportCreated', { type: 'LOST', description: 'dato-sensible-perro-marrón' })
    const mismatch = event('ReportCreated', { type: 'LOST' })
    mismatch.payload.reportId = randomUUID()
    const extraEnvelope = { ...event('ReportCreated', { type: 'LOST' }), publisherId: randomUUID() }
    const badReason = event('ReportClosed', { reason: 'LOST_FOREVER' })
    const noReason = event('ReportClosed', { type: 'LOST' })
    const future = event('ReportCreated', { type: 'LOST' }, { occurredAt: new Date(Date.now() + 3_600_000).toISOString() })
    const expectations = [
      [missingVersion, 'missing_schema_version'], [leaked, 'unexpected_payload_field'],
      [mismatch, 'report_identity_mismatch'], [extraEnvelope, 'unexpected_envelope_field'],
      [badReason, 'invalid_reason'], [noReason, 'missing_closure_reason'], [future, 'occurred_in_future'],
    ]
    for (const [body, error] of expectations) {
      const response = await post(body)
      check(response.status === 400 && response.json?.error === error, `${error}: ${response.status} ${response.raw}`)
      check(receipt(body.eventId) === '', `${error} leaves no receipt`)
    }
    const notJson = '{"eventId": "broken'
    const malformed = await post(notJson, { auth: token(notJson, { eventId: randomUUID() }) })
    check(malformed.status >= 400 && malformed.status < 600 && malformed.status !== 202, `malformed JSON ${malformed.status}`)
  })

  await scenario('authentication failures are rejected before any execution', async () => {
    const body = event('ReportCreated', { type: 'LOST' })
    const text = JSON.stringify(body)
    const before = executions()
    const missing = await post(text, { auth: null })
    check(missing.status === 401, `missing token ${missing.status}`)
    const forged = await post(text, { auth: token(text, { secret: random(48) }) })
    check(forged.status === 403, `forged signature ${forged.status}`)
    const expired = await post(text, { auth: token(text, { iat: Math.floor(Date.now() / 1000) - 900, exp: Math.floor(Date.now() / 1000) - 600 }) })
    check(expired.status === 403, `expired token ${expired.status}`)
    const after = executions()
    check(after === before, `no execution for rejected tokens (${before} -> ${after})`)
    check(receipt(body.eventId) === '', 'rejected tokens leave no receipt')
    // The counter is live: the same event with a valid token runs exactly one execution.
    const accepted = await post(text)
    await new Promise((resolve) => setTimeout(resolve, 1500))
    check(accepted.status === 202 && executions() === after + 1, `valid token counted once (${after} -> ${executions()})`)
  })

  await scenario('a valid token cannot authorize a different body or event', async () => {
    const original = JSON.stringify(event('ReportCreated', { type: 'LOST' }))
    const tampered = event('ReportCreated', { type: 'FOUND' })
    const replayed = await post(tampered, { auth: token(original, { eventId: tampered.eventId }) })
    check(replayed.status === 401 && replayed.json?.error === 'body_signature_mismatch', `tampered body ${replayed.raw}`)
    const text = JSON.stringify(tampered)
    const otherEvent = await post(text, { auth: token(text, { eventId: randomUUID() }) })
    check(otherEvent.status === 401 && otherEvent.json?.error === 'token_event_mismatch', `event mismatch ${otherEvent.raw}`)
    const longLived = await post(text, { auth: token(text, { exp: Math.floor(Date.now() / 1000) + 86_400 }) })
    check(longLived.status === 401 && longLived.json?.error === 'invalid_token_claims', `long-lived token ${longLived.raw}`)
    check(receipt(tampered.eventId) === '', 'no receipt for rebound tokens')
  })

  await scenario('ReportSnapshot is excluded from business actions', async () => {
    const snapshot = event('ReportSnapshot', { type: 'LOST', species: 'DOG', status: 'PUBLISHED' })
    const response = await post(snapshot)
    check(response.status === 202 && response.json?.skipped === 'SNAPSHOT_EXCLUDED', `snapshot ${response.raw}`)
    check(receipt(snapshot.eventId) === '' && notifications(snapshot.eventId) === 0, 'snapshot has no effect')
  })

  await scenario('historical replay older than the window is recorded and never acted on', async () => {
    const stale = event('ReportCreated', { type: 'LOST' }, { occurredAt: new Date(Date.now() - 30 * 86_400_000).toISOString() })
    const response = await post(stale)
    check(response.status === 202 && response.json?.skipped === 'STALE', `stale ${response.raw}`)
    check(receipt(stale.eventId) === 'SKIPPED:1:STALE' && notifications(stale.eventId) === 0, 'stale receipt without effect')
    const again = await post(stale)
    check(again.status === 202 && again.json?.skipped === 'STALE', 'stale redelivery stays skipped')
  })

  await scenario('temporary downstream failure releases the event and a retry completes it once', async () => {
    const body = event('ReportCreated', { type: 'FOUND', species: 'DOG' })
    sql('REVOKE EXECUTE ON FUNCTION automation.complete_event(uuid, text, text, text) FROM automation_workflow')
    let failed
    try {
      failed = await post(body)
    } finally {
      sql('GRANT EXECUTE ON FUNCTION automation.complete_event(uuid, text, text, text) TO automation_workflow')
    }
    check(failed.status === 500 && failed.json?.error === 'action_failed', `downstream failure ${failed.raw}`)
    check(receipt(body.eventId) === 'FAILED:1:', `failed receipt ${receipt(body.eventId)}`)
    check(notifications(body.eventId) === 0, 'no effect while the action fails')
    const retried = await post(body)
    check(retried.status === 202, `retry after recovery ${retried.status}`)
    check(receipt(body.eventId) === 'COMPLETED:2:internal-summary' && notifications(body.eventId) === 1, 'completed once')
  })

  await scenario('interrupted executions are recovered after the lease and live leases are respected', async () => {
    const interrupted = event('ReportUpdated', { type: 'LOST' })
    sql(`INSERT INTO automation.event_receipt (event_id, aggregate_id, event_type, schema_version, occurred_at, status, lease_until)
         VALUES ('${interrupted.eventId}', '${interrupted.aggregateId}', 'ReportUpdated', 2, now(), 'PROCESSING', now() - interval '1 second')`)
    const recovered = await post(interrupted)
    check(recovered.status === 202 && receipt(interrupted.eventId) === 'COMPLETED:2:internal-summary', `recovered ${recovered.status}`)
    const live = event('ReportUpdated', { type: 'LOST' })
    sql(`INSERT INTO automation.event_receipt (event_id, aggregate_id, event_type, schema_version, occurred_at, status, lease_until)
         VALUES ('${live.eventId}', '${live.aggregateId}', 'ReportUpdated', 2, now(), 'PROCESSING', now() + interval '2 minutes')`)
    const busy = await post(live)
    check(busy.status === 409 && busy.json?.error === 'event_in_progress', `live lease ${busy.raw}`)
    check(notifications(live.eventId) === 0, 'no effect while another execution holds the lease')
    const conflicting = { ...first, aggregateId: randomUUID() }
    conflicting.payload = { ...first.payload, reportId: conflicting.aggregateId }
    const conflict = await post(conflicting)
    check(conflict.status === 422 && conflict.json?.error === 'event_identity_conflict', `identity conflict ${conflict.raw}`)
  })

  await scenario('deduplication survives an n8n restart', async () => {
    run('docker', [...compose, 'restart', 'n8n'], { stdio: 'ignore' })
    await waitForWebhook()
    const duplicate = await post(first)
    check(duplicate.status === 200 && duplicate.json?.duplicate === true, `duplicate after restart ${duplicate.status}`)
    const fresh = event('ReportCreated', { type: 'LOST', species: 'DOG' })
    const created = await post(fresh)
    check(created.status === 202 && notifications(fresh.eventId) === 1, 'new event after restart')
  })

  await scenario('no secret or personal data in logs, stored executions or the export', async () => {
    const logs = run('docker', [...compose, 'logs', '--no-color', 'n8n', 'n8n-db']).stdout
    const stored = sql('SELECT coalesce(string_agg(data, \'\'), \'\') FROM execution_data')
    const exported = readFileSync(workflowPath, 'utf8')
    for (const [label, value] of Object.entries(env)) {
      if (!/SECRET|PASSWORD|KEY/.test(label)) continue
      check(!logs.includes(value), `${label} absent from logs`)
      check(!stored.includes(value), `${label} absent from stored executions`)
      check(!exported.includes(value), `${label} absent from the workflow export`)
    }
    check(!logs.includes('dato-sensible-perro-marrón') && !stored.includes('dato-sensible-perro-marrón'),
      'rejected personal text absent from logs and executions')
    check(!/"(password|secret|token)"\s*:/i.test(exported), 'export contains no credential values')
  })
} catch (error) {
  failures++
  console.error(`Test run aborted: ${error.message}`)
} finally {
  if (!keep) {
    run('docker', [...compose, 'down', '-v', '--remove-orphans'], { stdio: 'ignore', allowFailure: true })
  }
}

console.log('')
console.log(failures === 0 ? `PASS: ${passed} checks` : `FAILED: ${failures} failure(s), ${passed} checks passed`)
process.exitCode = failures === 0 ? 0 : 1
