import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const workflowPath = fileURLToPath(new URL('./huellamap-report-webhook.json', import.meta.url))
const raw = readFileSync(workflowPath, 'utf8')
const workflow = JSON.parse(raw)

const failures = []
const check = (condition, message) => {
  if (!condition) failures.push(message)
}

check(workflow.id === 'huellamap-report-automation', 'workflow id must be huellamap-report-automation')
check(workflow.active === false, 'the versioned workflow must stay inactive until explicitly activated')
check(workflow.settings?.executionOrder === 'v1', 'executionOrder must be v1')

const nodes = new Map((workflow.nodes ?? []).map((node) => [node.name, node]))
const webhook = nodes.get('Evento de reporte HuellaMap')
check(webhook?.type === 'n8n-nodes-base.webhook', 'missing webhook node')
check(webhook?.parameters?.httpMethod === 'POST', 'webhook must use POST')
check(webhook?.parameters?.path === 'huellamap-report', 'webhook path must be the production path')
check(webhook?.parameters?.authentication === 'headerAuth', 'webhook must use Header Auth')
check(webhook?.parameters?.responseMode === 'responseNode', 'webhook must respond from a response node')
check(webhook?.credentials?.httpHeaderAuth?.id === 'huellamap-webhook-secret',
  'webhook must reference the fixed Header Auth credential id')
check(webhook?.credentials?.httpHeaderAuth?.name === 'HuellaMap Webhook Secret',
  'webhook must reference the documented Header Auth credential name')

const summaries = [
  ['Resumen reporte perdido', 'perdida'],
  ['Resumen reporte encontrado', 'encontrada'],
  ['Resumen reporte avistado', 'avistamiento'],
  ['Resumen reporte actualizado', 'actualizado'],
  ['Resumen reporte adopción', 'adopción'],
  ['Resumen cierre de reporte', 'cerró'],
]
for (const [nodeName, spanishWord] of summaries) {
  const node = nodes.get(nodeName)
  check(node?.type === 'n8n-nodes-base.set', `missing branch node ${nodeName}`)
  const serialized = JSON.stringify(node?.parameters ?? {})
  check(serialized.includes(spanishWord), `${nodeName} must contain the Spanish summary word ${spanishWord}`)
}

check(nodes.has('Tipo de evento'), 'missing event-type switch')
check(nodes.has('Tipo de reporte'), 'missing report-type switch')
check(nodes.has('¿Evento ya procesado?'), 'missing idempotency branch')
check(nodes.has('Registrar resumen idempotente'), 'missing idempotency persistence node')
check(nodes.has('Responder evento procesado'), 'missing accepted response node')
check(nodes.has('Responder evento duplicado'), 'missing duplicate response node')

const reportSwitch = JSON.stringify(nodes.get('Tipo de reporte')?.parameters ?? {})
for (const type of ['LOST', 'FOUND', 'SIGHTED', 'ADOPTION']) {
  check(reportSwitch.includes(type), `report-type switch must branch on ${type}`)
}
check(JSON.stringify(nodes.get('Tipo de evento')?.parameters ?? {}).includes('ReportClosed'),
  'event-type switch must support ReportClosed')
check(JSON.stringify(nodes.get('Tipo de evento')?.parameters ?? {}).includes('ReportUpdated'),
  'event-type switch must support ReportUpdated')

const forbiddenPayloadTerms = ['latitude', 'longitude', 'publisherId', 'actorId', 'description',
  'objectKey', 'signedUrl', 'accessToken', 'image']
for (const term of forbiddenPayloadTerms) {
  check(!raw.includes(term), `workflow export must not reference private payload field ${term}`)
}

const secretPatterns = [/X-HuellaMap-Webhook-Secret["']?\s*:\s*["'][^"']+["']/i,
  /(?:password|secret|token)["']?\s*[:=]\s*["'][^"']{8,}["']/i]
for (const pattern of secretPatterns) {
  check(!pattern.test(raw), 'workflow export must not contain committed secret values')
}

if (failures.length > 0) {
  console.error('n8n workflow validation failed:')
  for (const failure of failures) console.error(`- ${failure}`)
  process.exit(1)
}

console.log('PASS: n8n workflow contract, Spanish summaries, branching, idempotency, and secret hygiene')
