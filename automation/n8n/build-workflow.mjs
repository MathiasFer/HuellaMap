#!/usr/bin/env node
// Generates huellamap-report-webhook.json deterministically from this file and src/*.js.
// The JSON export is the reviewed, versioned artifact that n8n imports; this generator keeps the
// embedded Code node logic identical to the unit-tested modules.
//
//   node automation/n8n/build-workflow.mjs          write the export
//   node automation/n8n/build-workflow.mjs --check  fail if the export is out of date
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));
const output = join(root, 'huellamap-report-webhook.json');

export const WORKFLOW_ID = 'huellamap-report-automation';
export const JWT_CREDENTIAL = { id: 'huellamap-webhook-jwt', name: 'HuellaMap Reports JWT' };
export const DB_CREDENTIAL = { id: 'huellamap-automation-db', name: 'HuellaMap Automation DB' };
export const WEBHOOK_PATH = 'huellamap-report';
export const ACTION = 'internal-summary';

function embedded(file) {
  const source = readFileSync(join(root, 'src', file), 'utf8').replace(/\r\n/g, '\n');
  const match = source.match(/\/\/ @n8n-embed-begin\n([\s\S]*?)\/\/ @n8n-embed-end/);
  if (!match) throw new Error(`Missing embed markers in src/${file}`);
  return match[1].trimEnd();
}

const id = (n) => `a1000000-0000-4000-8000-${n.toString(16).padStart(12, '0')}`;

const condition = (key, left, right) => ({
  conditions: {
    options: { caseSensitive: true, leftValue: '', typeValidation: 'strict', version: 2 },
    conditions: [{ id: key, leftValue: left, rightValue: right, operator: { type: 'string', operation: 'equals' } }],
    combinator: 'and',
  },
  renameOutput: true,
});

const switchNode = (n, name, position, rules, fallback) => ({
  id: id(n), name, type: 'n8n-nodes-base.switch', typeVersion: 3, position,
  parameters: {
    rules: { values: rules.map(([key, left, right, label]) => ({ ...condition(key, left, right), outputKey: label })) },
    options: fallback ? { fallbackOutput: 'extra', renameFallbackOutput: fallback } : {},
  },
});

const code = (n, name, position, jsCode) => ({
  id: id(n), name, type: 'n8n-nodes-base.code', typeVersion: 2, position,
  parameters: { jsCode },
});

const postgres = (n, name, position, query, parameter, extra = {}) => ({
  id: id(n), name, type: 'n8n-nodes-base.postgres', typeVersion: 2.6, position,
  parameters: { operation: 'executeQuery', query, options: { queryReplacement: parameter } },
  credentials: { postgres: DB_CREDENTIAL },
  ...extra,
});

const SPECIES = "({DOG:'perro',CAT:'gato',OTHER:'animal'})[$json.species] || 'animal'";
const REASONS = "({REUNITED:'reunido con su familia',ADOPTED:'adoptado',EXPIRED:'expirado',REMOVED:'retirado'})[$json.reason] || 'cerrado'";
const summary = (n, name, position, kind, text) => ({
  id: id(n), name, type: 'n8n-nodes-base.set', typeVersion: 3.4, position,
  parameters: {
    assignments: {
      assignments: [
        { id: id(0x100 + n), name: 'kind', value: kind, type: 'string' },
        { id: id(0x200 + n), name: 'summary', value: `=${text}`, type: 'string' },
      ],
    },
    includeOtherFields: true,
    options: {},
  },
});

const VALIDATE = `${embedded('event-validation.js')}

// Glue: the Webhook node already verified the HS256 token signature and expiry before this
// execution started. Bind it to the raw body and validate the envelope.
const crypto = require('crypto');
const item = $input.first();
const raw = item.binary && item.binary.data
  ? await this.helpers.getBinaryDataBuffer(0, 'data')
  : Buffer.alloc(0);
const bodySha256 = crypto.createHash('sha256').update(raw).digest('base64url');
const result = evaluateDelivery({
  body: item.json.body,
  claims: item.json.jwtPayload,
  bodySha256,
  nowMs: Date.now(),
});
return [{ json: result }];`;

const RESPONSES = embedded('responses.js');

const nodes = [
  {
    id: id(1), name: 'Evento de reporte HuellaMap', type: 'n8n-nodes-base.webhook', typeVersion: 2,
    position: [-200, 300], webhookId: WEBHOOK_PATH,
    parameters: {
      httpMethod: 'POST', path: WEBHOOK_PATH, authentication: 'jwtAuth', responseMode: 'responseNode',
      options: { rawBody: true },
    },
    credentials: { jwtAuth: JWT_CREDENTIAL },
  },
  code(2, 'Validar evento', [40, 300], VALIDATE),
  switchNode(3, '¿Evento aceptado?', [260, 300],
    [['accepted-condition', '={{ $json.outcome }}', 'ACCEPT', 'Aceptado']], 'Rechazado o excluido'),
  code(4, 'Preparar respuesta de validación', [480, 560],
    `${RESPONSES}\n\nreturn [{ json: responseForValidation($json) }];`),
  postgres(5, 'Reclamar evento', [480, 200],
    "SELECT decision, attempts, message FROM automation.claim_event(($1::jsonb->>'eventId')::uuid, ($1::jsonb->>'aggregateId')::uuid, $1::jsonb->>'eventType', ($1::jsonb->>'schemaVersion')::integer, ($1::jsonb->>'occurredAt')::timestamptz);",
    '={{ JSON.stringify($json.event) }}'),
  switchNode(6, '¿Procesar evento?', [700, 200],
    [['proceed-condition', '={{ $json.decision }}', 'PROCEED', 'Procesar']], 'Duplicado u omitido'),
  code(7, 'Preparar respuesta de reclamo', [920, 560],
    `${RESPONSES}\n\nconst eventId = $('Validar evento').first().json.eventId;\nreturn [{ json: responseForClaim($json.decision, eventId, $json.message) }];`),
  code(8, 'Preparar evento', [920, 120], "return [{ json: $('Validar evento').first().json.event }];"),
  switchNode(9, 'Tipo de evento', [1140, 120], [
    ['event-closed-condition', '={{ $json.eventType }}', 'ReportClosed', 'Cierre'],
    ['event-updated-condition', '={{ $json.eventType }}', 'ReportUpdated', 'Actualización'],
    ['event-created-condition', '={{ $json.eventType }}', 'ReportCreated', 'Creación'],
  ]),
  switchNode(10, 'Tipo de reporte', [1360, 260], [
    ['type-lost-condition', '={{ $json.reportType }}', 'LOST', 'Perdido'],
    ['type-found-condition', '={{ $json.reportType }}', 'FOUND', 'Encontrado'],
    ['type-sighted-condition', '={{ $json.reportType }}', 'SIGHTED', 'Avistado'],
    ['type-adoption-condition', '={{ $json.reportType }}', 'ADOPTION', 'Adopción'],
  ], 'Tipo desconocido'),
  summary(11, 'Resumen cierre de reporte', [1360, -180], 'REPORT_CLOSED', `El reporte se cerró: {{ ${REASONS} }}.`),
  summary(12, 'Resumen reporte actualizado', [1360, 20], 'REPORT_UPDATED', 'Reporte actualizado en HuellaMap.'),
  summary(13, 'Resumen reporte perdido', [1600, 60], 'LOST_CREATED',
    `Reporte de mascota perdida: se busca un {{ ${SPECIES} }} en HuellaMap.`),
  summary(14, 'Resumen reporte encontrado', [1600, 220], 'FOUND_CREATED',
    `Reporte de mascota encontrada: se encontró un {{ ${SPECIES} }} y se busca a su familia.`),
  summary(15, 'Resumen reporte avistado', [1600, 380], 'SIGHTED_CREATED',
    `Reporte de avistamiento: se vio un {{ ${SPECIES} }} cerca de la zona reportada.`),
  summary(16, 'Resumen reporte adopción', [1600, 540], 'ADOPTION_CREATED',
    `Reporte de adopción: un {{ ${SPECIES} }} busca un hogar.`),
  summary(17, 'Resumen genérico', [1600, 700], 'MANUAL_REVIEW',
    'Evento de reporte recibido con tipo desconocido; requiere revisión manual.'),
  postgres(18, 'Registrar notificación', [1860, 260],
    "SELECT decision, message FROM automation.complete_event(($1::jsonb->>'eventId')::uuid, $1::jsonb->>'action', $1::jsonb->>'kind', $1::jsonb->>'summary');",
    `={{ JSON.stringify({ eventId: $json.eventId, action: '${ACTION}', kind: $json.kind, summary: $json.summary }) }}`,
    { onError: 'continueErrorOutput' }),
  code(19, 'Preparar confirmación', [2100, 160], [
    "const event = $('Preparar evento').first().json;",
    "const duplicate = $json.decision === 'DUPLICATE';",
    'return [{ json: { httpStatus: duplicate ? 200 : 202, body: {',
    '  accepted: true, duplicate, eventId: event.eventId, eventType: event.eventType,',
    '  reportType: event.reportType, summary: $json.message,',
    '} } }];',
  ].join('\n')),
  postgres(20, 'Liberar evento fallido', [2100, 400],
    "SELECT automation.fail_event(($1::jsonb->>'eventId')::uuid, $1::jsonb->>'error');",
    "={{ JSON.stringify({ eventId: $('Preparar evento').first().json.eventId, error: 'action_failed' }) }}",
    { onError: 'continueRegularOutput' }),
  code(21, 'Preparar respuesta de fallo', [2340, 400], [
    "const eventId = $('Preparar evento').first().json.eventId;",
    "return [{ json: { httpStatus: 500, body: { accepted: false, eventId, error: 'action_failed' } } }];",
  ].join('\n')),
  {
    id: id(22), name: 'Responder', type: 'n8n-nodes-base.respondToWebhook', typeVersion: 1.1,
    position: [2580, 300],
    parameters: {
      respondWith: 'json',
      responseBody: '={{ JSON.stringify($json.body) }}',
      options: { responseCode: '={{ $json.httpStatus }}' },
    },
  },
  {
    id: id(23), name: 'Mantenimiento diario', type: 'n8n-nodes-base.scheduleTrigger', typeVersion: 1.2,
    position: [-200, 800],
    parameters: { rule: { interval: [{ field: 'hours', hoursInterval: 24 }] } },
  },
  postgres(24, 'Depurar registros vencidos', [40, 800],
    'SELECT receipts, notifications FROM automation.prune_expired($1::integer);', '={{ 5000 }}'),
];

const link = (...targets) => ({ main: targets.map((t) => (t ? [{ node: t, type: 'main', index: 0 }] : [])) });

const connections = {
  'Evento de reporte HuellaMap': link('Validar evento'),
  'Validar evento': link('¿Evento aceptado?'),
  '¿Evento aceptado?': link('Reclamar evento', 'Preparar respuesta de validación'),
  'Preparar respuesta de validación': link('Responder'),
  'Reclamar evento': link('¿Procesar evento?'),
  '¿Procesar evento?': link('Preparar evento', 'Preparar respuesta de reclamo'),
  'Preparar respuesta de reclamo': link('Responder'),
  'Preparar evento': link('Tipo de evento'),
  'Tipo de evento': link('Resumen cierre de reporte', 'Resumen reporte actualizado', 'Tipo de reporte'),
  'Tipo de reporte': link('Resumen reporte perdido', 'Resumen reporte encontrado', 'Resumen reporte avistado',
    'Resumen reporte adopción', 'Resumen genérico'),
  'Resumen cierre de reporte': link('Registrar notificación'),
  'Resumen reporte actualizado': link('Registrar notificación'),
  'Resumen reporte perdido': link('Registrar notificación'),
  'Resumen reporte encontrado': link('Registrar notificación'),
  'Resumen reporte avistado': link('Registrar notificación'),
  'Resumen reporte adopción': link('Registrar notificación'),
  'Resumen genérico': link('Registrar notificación'),
  'Registrar notificación': link('Preparar confirmación', 'Liberar evento fallido'),
  'Preparar confirmación': link('Responder'),
  'Liberar evento fallido': link('Preparar respuesta de fallo'),
  'Preparar respuesta de fallo': link('Responder'),
  'Mantenimiento diario': link('Depurar registros vencidos'),
};

export const workflow = {
  id: WORKFLOW_ID,
  name: 'HuellaMap report event automation',
  active: false,
  nodes,
  connections,
  settings: {
    executionOrder: 'v1',
    saveDataSuccessExecution: 'none',
    saveDataErrorExecution: 'all',
    saveManualExecutions: false,
    saveExecutionProgress: false,
    executionTimeout: 60,
    callerPolicy: 'workflowsFromSameOwner',
    timezone: 'America/Guayaquil',
  },
  versionId: 'c1000000-0000-4000-8000-000000000043',
  meta: { templateCredsSetupCompleted: true },
  pinData: {},
  tags: [],
};

const rendered = `${JSON.stringify(workflow, null, 2)}\n`;

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  if (process.argv.includes('--check')) {
    const current = readFileSync(output, 'utf8').replace(/\r\n/g, '\n');
    if (current !== rendered) {
      console.error('huellamap-report-webhook.json is out of date. Run node automation/n8n/build-workflow.mjs.');
      process.exit(1);
    }
    console.log('Workflow export matches its sources.');
  } else {
    writeFileSync(output, rendered);
    console.log(`Wrote ${output}`);
  }
}
