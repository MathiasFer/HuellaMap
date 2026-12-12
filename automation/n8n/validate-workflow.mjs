// Offline contract and security validation of the versioned workflow export. No n8n needed.
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const workflowPath = fileURLToPath(new URL('./huellamap-report-webhook.json', import.meta.url))
const raw = readFileSync(workflowPath, 'utf8')
const workflow = JSON.parse(raw)

const failures = []
const check = (condition, message) => {
  if (!condition) failures.push(message)
}

const build = spawnSync(process.execPath, [fileURLToPath(new URL('./build-workflow.mjs', import.meta.url)), '--check'],
  { encoding: 'utf8' })
check(build.status === 0, 'the export must be regenerated from build-workflow.mjs and src/*.js')

check(workflow.id === 'huellamap-report-automation', 'workflow id must be huellamap-report-automation')
check(workflow.active === false, 'the versioned workflow must stay inactive until explicitly activated')
check(workflow.settings?.executionOrder === 'v1', 'executionOrder must be v1')
check(workflow.settings?.saveDataSuccessExecution === 'none', 'successful executions must not be stored')
check(workflow.settings?.saveManualExecutions === false, 'manual executions must not be stored')
check(Number.isInteger(workflow.settings?.executionTimeout) && workflow.settings.executionTimeout <= 120,
  'the workflow must have a bounded execution timeout')

const nodes = new Map((workflow.nodes ?? []).map((node) => [node.name, node]))
check(nodes.size === (workflow.nodes ?? []).length, 'node names must be unique')
check(new Set(workflow.nodes.map((node) => node.id)).size === workflow.nodes.length, 'node ids must be unique')

const webhook = nodes.get('Evento de reporte HuellaMap')
check(webhook?.type === 'n8n-nodes-base.webhook', 'missing webhook node')
check(webhook?.parameters?.httpMethod === 'POST', 'webhook must use POST')
check(webhook?.parameters?.path === 'huellamap-report', 'webhook path must be the production path')
check(webhook?.parameters?.authentication === 'jwtAuth', 'webhook must verify the HS256 token natively')
check(webhook?.credentials?.jwtAuth?.id === 'huellamap-webhook-jwt', 'webhook must reference the fixed JWT credential')
check(webhook?.parameters?.responseMode === 'responseNode', 'webhook must respond only after durable processing')
check(webhook?.parameters?.options?.rawBody === true, 'webhook must expose the raw body for hash binding')

const allowedTypes = new Set(['n8n-nodes-base.webhook', 'n8n-nodes-base.code', 'n8n-nodes-base.switch',
  'n8n-nodes-base.postgres', 'n8n-nodes-base.set', 'n8n-nodes-base.respondToWebhook',
  'n8n-nodes-base.scheduleTrigger'])
for (const node of workflow.nodes) {
  check(allowedTypes.has(node.type), `${node.name} uses ${node.type}: no external notification channel is in scope`)
  if (node.type === 'n8n-nodes-base.postgres') {
    check(node.credentials?.postgres?.id === 'huellamap-automation-db', `${node.name} must use the automation role`)
    check(/automation\.(claim_event|complete_event|fail_event|prune_expired)\(/.test(node.parameters?.query ?? ''),
      `${node.name} may only call the automation functions`)
  }
  if (node.type === 'n8n-nodes-base.code') {
    const requires = [...(node.parameters?.jsCode ?? '').matchAll(/require\(['"]([^'"]+)['"]\)/g)].map((m) => m[1])
    check(requires.every((name) => name === 'crypto'), `${node.name} may only require crypto`)
  }
}

for (const name of ['Validar evento', '¿Evento aceptado?', 'Reclamar evento', '¿Procesar evento?', 'Tipo de evento',
  'Tipo de reporte', 'Registrar notificación', 'Liberar evento fallido', 'Responder', 'Depurar registros vencidos']) {
  check(nodes.has(name), `missing node ${name}`)
}
check(nodes.get('Registrar notificación')?.onError === 'continueErrorOutput',
  'a failed action must release the event and answer 503')

const summaries = [
  ['Resumen reporte perdido', 'perdida'], ['Resumen reporte encontrado', 'encontrada'],
  ['Resumen reporte avistado', 'avistamiento'], ['Resumen reporte actualizado', 'actualizado'],
  ['Resumen reporte adopción', 'adopción'], ['Resumen cierre de reporte', 'cerró'],
  ['Resumen genérico', 'revisión manual'],
]
for (const [nodeName, spanishWord] of summaries) {
  const serialized = JSON.stringify(nodes.get(nodeName)?.parameters ?? {})
  check(nodes.get(nodeName)?.type === 'n8n-nodes-base.set', `missing branch node ${nodeName}`)
  check(serialized.includes(spanishWord), `${nodeName} must contain the Spanish summary word ${spanishWord}`)
}
const reportSwitch = JSON.stringify(nodes.get('Tipo de reporte')?.parameters ?? {})
for (const type of ['LOST', 'FOUND', 'SIGHTED', 'ADOPTION']) {
  check(reportSwitch.includes(`"${type}"`), `report-type switch must branch on ${type}`)
}
const eventSwitch = JSON.stringify(nodes.get('Tipo de evento')?.parameters ?? {})
for (const type of ['ReportCreated', 'ReportUpdated', 'ReportClosed']) {
  check(eventSwitch.includes(`"${type}"`), `event-type switch must route ${type}`)
}
check(!eventSwitch.includes('ReportSnapshot'), 'snapshots must never reach business routing')

// Every connection targets an existing node; every webhook path ends in the response node.
for (const [source, outputs] of Object.entries(workflow.connections ?? {})) {
  check(nodes.has(source), `connection from unknown node ${source}`)
  for (const output of outputs.main ?? []) {
    for (const target of output ?? []) check(nodes.has(target.node), `connection to unknown node ${target.node}`)
  }
}
const verdicts = new Map()
const reachesResponse = (name) => {
  if (name === 'Responder') return true
  if (verdicts.has(name)) return verdicts.get(name)
  verdicts.set(name, false) // a cycle never reaches the response
  const outputs = workflow.connections?.[name]?.main ?? []
  const verdict = outputs.length > 0 && outputs.every((output) => (output ?? []).length > 0
    && output.every((target) => reachesResponse(target.node)))
  verdicts.set(name, verdict)
  return verdict
}
check(reachesResponse('Evento de reporte HuellaMap'), 'every webhook branch must end in the response node')

const forbiddenPayloadTerms = ['latitude', 'longitude', 'publisherId', 'actorId', 'description',
  'objectKey', 'signedUrl', 'accessToken', 'contact', 'phone', 'email']
for (const term of forbiddenPayloadTerms) {
  check(!raw.includes(term), `workflow export must not reference private payload field ${term}`)
}
const secretPatterns = [/(?:password|passphrase|secret|token|apiKey)["']?\s*[:=]\s*["'][^"'{]{8,}["']/i,
  /Bearer\s+[A-Za-z0-9._-]{20,}/, /-----BEGIN [A-Z ]*PRIVATE KEY-----/]
for (const pattern of secretPatterns) {
  check(!pattern.test(raw), `workflow export must not contain committed secret values (${pattern})`)
}

if (failures.length > 0) {
  console.error('n8n workflow validation failed:')
  for (const failure of failures) console.error(`- ${failure}`)
  process.exit(1)
}

console.log('PASS: n8n workflow contract, routing, deduplication, response semantics and secret hygiene')
