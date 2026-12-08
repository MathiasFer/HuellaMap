import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url))
const envFile = resolve(root, '.env')
if (existsSync(envFile)) {
  try {
    process.loadEnvFile(envFile)
  } catch (error) {
    console.warn(`Could not load ${envFile}: ${error.message}`)
  }
}

const secret = process.env.LOCAL_N8N_WEBHOOK_SECRET || process.env.N8N_WEBHOOK_SECRET || ''
if (!secret.trim()) {
  console.error('Set LOCAL_N8N_WEBHOOK_SECRET (or N8N_WEBHOOK_SECRET) before testing the workflow.')
  process.exit(1)
}

const port = process.env.LOCAL_N8N_PORT || '5680'
const webhook = `http://127.0.0.1:${port}/webhook/huellamap-report`

function event({ eventId = randomUUID(), eventType = 'ReportCreated', type, reason, aggregateId = randomUUID() }) {
  const payload = { reportId: aggregateId, species: 'CAT' }
  if (type) payload.type = type
  if (reason) payload.reason = reason
  return { eventId, aggregateId, eventType, occurredAt: new Date().toISOString(), payload }
}

async function post(body, headerSecret) {
  const headers = { 'Content-Type': 'application/json' }
  if (headerSecret !== undefined) headers['X-HuellaMap-Webhook-Secret'] = headerSecret
  const response = await fetch(webhook, { method: 'POST', headers, body: JSON.stringify(body) })
  const text = await response.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch (error) {
    json = null
  }
  return { status: response.status, json, text }
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function docker(args) {
  const result = spawnSync('docker', ['compose', '--profile', 'automation', ...args], {
    cwd: root,
    stdio: 'inherit',
  })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`docker compose ${args.join(' ')} failed with exit code ${result.status}`)
}

async function waitForN8n(timeoutMs = 120_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/healthz`)
      if (response.ok) return
    } catch (error) {
      // n8n is still starting.
    }
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 2000))
  }
  throw new Error(`n8n did not become healthy on 127.0.0.1:${port}`)
}

function readState() {
  const result = spawnSync('docker', ['compose', '--profile', 'automation', 'exec', '-T', 'n8n',
    'cat', '/home/node/.n8n/huellamap-automation-state.json'], { cwd: root, encoding: 'utf8' })
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`Could not read the n8n deduplication state: ${result.stderr || result.stdout}`)
  }
  return JSON.parse(result.stdout)
}

async function run() {
  const unauthenticated = await post(event({ type: 'LOST' }), 'wrong-secret')
  assert(unauthenticated.status === 403, `Unauthorized webhook must be rejected with 403, received ${unauthenticated.status}`)
  console.log('PASS: unauthorized webhook rejected with HTTP 403')

  const branchCases = [
    ['LOST', 'perdida'],
    ['FOUND', 'encontrada'],
    ['SIGHTED', 'avistamiento'],
    ['ADOPTION', 'adopción'],
  ]
  const sent = []
  for (const [type, expectedWord] of branchCases) {
    const payload = event({ type })
    const result = await post(payload, secret)
    assert(result.status === 202, `${type} event must return 202, received ${result.status}: ${result.text.slice(0, 200)}`)
    assert(result.json, `${type} event did not return a JSON summary`)
    assert(result.json.duplicate === false, `${type} event must not be marked duplicate`)
    assert(result.json.reportType === type, `${type} branch returned reportType ${result.json.reportType}`)
    assert(String(result.json.summary).toLowerCase().includes(expectedWord),
      `${type} summary is missing the Spanish word ${expectedWord}: ${result.json.summary}`)
    sent.push({ payload, summary: result.json.summary })
    console.log(`PASS: ${type} branch produced: ${result.json.summary}`)
  }

  const updated = event({ eventType: 'ReportUpdated' })
  const updateResult = await post(updated, secret)
  assert(updateResult.status === 202, `Update event must return 202, received ${updateResult.status}: ${updateResult.text.slice(0, 200)}`)
  assert(updateResult.json, 'Update event did not return a JSON summary')
  assert(String(updateResult.json.summary).toLowerCase().includes('actualizado'),
    `Update summary is missing the Spanish word actualizado: ${updateResult.json.summary}`)
  sent.push({ payload: updated, summary: updateResult.json.summary })
  console.log(`PASS: update branch produced: ${updateResult.json.summary}`)

  const duplicate = await post(sent[0].payload, secret)
  assert(duplicate.status === 200, `Duplicate event must return 200, received ${duplicate.status}: ${duplicate.text.slice(0, 200)}`)
  assert(duplicate.json, 'Duplicate event did not return a JSON summary')
  assert(duplicate.json.duplicate === true, 'Duplicate event was not detected')
  assert(duplicate.json.summary === sent[0].summary,
    'Duplicate event must return the original Spanish summary without repeating the effect')
  console.log('PASS: duplicate event returned the original summary without a new branch effect')

  const closed = event({ eventType: 'ReportClosed', reason: 'REUNITED' })
  const closure = await post(closed, secret)
  assert(closure.status === 202, `Closure event must return 202, received ${closure.status}: ${closure.text.slice(0, 200)}`)
  assert(closure.json, 'Closure event did not return a JSON summary')
  assert(String(closure.json.summary).includes('reunido con su familia'),
    `Closure summary is missing the Spanish reason: ${closure.json.summary}`)
  console.log(`PASS: closure branch produced: ${closure.json.summary}`)

  const state = readState()
  for (const { payload } of [...sent, { payload: closed }]) {
    assert(state.processed?.[payload.eventId], `Persisted deduplication state is missing ${payload.eventId}`)
  }
  const expectedIds = sent.length + 1
  assert(Object.keys(state.processed ?? {}).length >= expectedIds,
    'Persisted deduplication state does not contain all processed events')
  console.log(`PASS: ${expectedIds} event IDs persisted in the n8n volume`)

  const persistentEvent = event({ type: 'SIGHTED' })
  const beforeRecreation = await post(persistentEvent, secret)
  assert(beforeRecreation.status === 202, 'Persistent event must be accepted before recreation')
  console.log('Recreating the n8n container with the same data volume...')
  docker(['up', '-d', '--force-recreate', 'n8n'])
  await waitForN8n()
  let afterRecreation = null
  for (let attempt = 0; attempt < 30; attempt++) {
    afterRecreation = await post(persistentEvent, secret)
    if (afterRecreation.status !== 404) break
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 2000))
  }
  assert(afterRecreation.status === 200,
    `Workflow must remain active after container recreation, received ${afterRecreation.status}: ${afterRecreation.text.slice(0, 200)}`)
  assert(afterRecreation.json?.duplicate === true, 'Deduplication state must survive container recreation')
  console.log('PASS: workflow activation and deduplication state survived container recreation')
}

run().catch((error) => {
  console.error(`n8n workflow test failed: ${error.message}`)
  process.exitCode = 1
})
