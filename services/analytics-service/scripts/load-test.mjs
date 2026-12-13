// Local load test of HM-40 (k6, 50 VUs, 2 min) against the standalone Analytics stack.
//
// 1. Creates a throwaway RSA key and serves its JWKS on 127.0.0.1 so the service can verify a
//    locally signed ORGANIZATION token (no Keycloak needed; nothing leaves this machine).
// 2. Starts services/analytics-service/compose.yaml pointing OIDC at that JWKS.
// 3. Publishes synthetic Reports events to the stack's own Kafka (the real consumer path) and
//    waits until the API reflects them. Synthetic data exists only in this local database.
// 4. Runs tests/load/analytics-api.js with grafana/k6 in Docker.
//
// Usage: node services/analytics-service/scripts/load-test.mjs [reports=5000]
//        node services/analytics-service/scripts/load-test.mjs --events [reports=5000]
//          only prints the synthetic events (key|value lines) for another disposable stack.
import { spawnSync } from 'node:child_process'
import { createServer } from 'node:http'
import { generateKeyPairSync, createSign, randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

const root = fileURLToPath(new URL('../../../', import.meta.url))
const compose = ['compose', '-f', resolve(root, 'services/analytics-service/compose.yaml')]
const jwksPort = Number(process.env.LOAD_TEST_JWKS_PORT || 18089)
const issuer = 'http://huellamap-load-test.local/realms/huellamap'
const emitOnly = process.argv[2] === '--events'
const reports = Number((emitOnly ? process.argv[3] : process.argv[2]) || 5000)
const apiBase = 'http://127.0.0.1:8484'

function docker(args, options = {}) {
  const result = spawnSync('docker', args, { cwd: root, stdio: options.input ? ['pipe', 'inherit', 'inherit'] : 'inherit', ...options })
  if (result.status !== 0) {
    throw new Error('docker ' + args.slice(0, 3).join(' ') + ' falló')
  }
}

const base64url = (value) => Buffer.from(value).toString('base64url')

const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 })
const kid = randomUUID()
const jwks = JSON.stringify({ keys: [{ ...publicKey.export({ format: 'jwk' }), kid, alg: 'RS256', use: 'sig' }] })

function token() {
  const now = Math.floor(Date.now() / 1000)
  const header = base64url(JSON.stringify({ alg: 'RS256', typ: 'JWT', kid }))
  const claims = base64url(JSON.stringify({
    iss: issuer, sub: randomUUID(), aud: ['analytics-service'], iat: now, exp: now + 3600,
    realm_access: { roles: ['ORGANIZATION'] },
  }))
  const signature = createSign('RSA-SHA256').update(`${header}.${claims}`).sign(privateKey).toString('base64url')
  return `${header}.${claims}.${signature}`
}

function events() {
  const types = ['LOST', 'FOUND', 'SIGHTED', 'ADOPTION']
  const species = ['DOG', 'CAT', 'OTHER']
  const sizes = ['Pequeño', 'Mediano', 'Grande']
  const localities = ['Iñaquito', 'La Mariscal', 'Cumbayá', 'Conocoto', 'Tumbaco', 'Calderón', 'Quitumbe', 'Chillogallo']
  const lines = []
  const start = Date.parse('2026-01-01T12:00:00Z')
  for (let i = 0; i < reports; i++) {
    const id = randomUUID()
    const createdAt = new Date(start + i * Math.floor((330 * 86400000) / reports)).toISOString()
    const report = {
      id, type: types[i % 4], species: species[i % 3], sex: 'UNKNOWN', size: sizes[i % 3], ageRange: 'Adulto',
      locality: localities[i % localities.length], status: 'PUBLISHED', validUntil: '2031-01-01T00:00:00Z',
      createdAt, updatedAt: createdAt,
    }
    const envelope = (eventType, version, payload) => JSON.stringify({
      eventId: randomUUID(), aggregateId: id, eventType, occurredAt: createdAt,
      payload: { schemaVersion: 2, aggregateVersion: version, reportId: id, ...payload },
    })
    lines.push(`${id}|${envelope('ReportCreated', 0, { report })}`)
    if (i % 3 === 0) {
      const reason = ['REUNITED', 'ADOPTED', 'EXPIRED'][i % 9 / 3]
      lines.push(`${id}|${envelope('ReportClosed', 1, { reason })}`)
      const closedAt = new Date(Date.parse(createdAt) + (24 + (i % 200)) * 3600000).toISOString()
      lines.push(`${id}|${envelope('ReportSnapshot', 1, { report: { ...report, status: 'CLOSED', updatedAt: closedAt } })}`)
    }
  }
  return lines
}

async function waitFor(check, seconds, what) {
  for (let i = 0; i < seconds; i++) {
    try {
      if (await check()) return
    } catch { /* not ready yet */ }
    await new Promise((done) => setTimeout(done, 1000))
  }
  throw new Error('Tiempo agotado esperando ' + what)
}

if (emitOnly) {
  // A pipe on Linux is written asynchronously: exit only after the whole fixture is flushed.
  await new Promise((flushed) => process.stdout.write(events().join('\n') + '\n', flushed))
  process.exit(0)
}

const server = createServer((request, response) => {
  response.writeHead(request.url === '/jwks.json' ? 200 : 404, { 'Content-Type': 'application/json' })
  response.end(request.url === '/jwks.json' ? jwks : '{}')
})
await new Promise((ready) => server.listen(jwksPort, '127.0.0.1', ready))
try {
  const env = {
    ...process.env,
    OIDC_ISSUER_URI: issuer,
    OIDC_JWKS_URI: `http://host.docker.internal:${jwksPort}/jwks.json`,
    OIDC_AUDIENCES: 'analytics-service',
  }
  docker([...compose, 'up', '-d', '--build', '--wait'], { env })
  const bearer = token()
  const summary = async () => {
    const response = await fetch(`${apiBase}/api/analytics/reports/summary?from=2026-01-01&to=2026-12-31`,
      { headers: { Authorization: `Bearer ${bearer}` } })
    if (response.status !== 200) throw new Error('HTTP ' + response.status)
    // An empty or small cohort is suppressed for privacy (data = null): count it as 0.
    return (await response.json()).data?.totalReports ?? 0
  }
  const before = await summary()
  docker([...compose, 'exec', '-T', 'kafka', '/opt/kafka/bin/kafka-console-producer.sh', '--bootstrap-server',
    'localhost:9092', '--topic', 'reports.events', '--property', 'parse.key=true', '--property', 'key.separator=|'],
  { input: events().join('\n') + '\n', env })
  await waitFor(async () => (await summary()) >= before + reports, 300, 'la proyección de los eventos')
  console.log(`Proyectados ${await summary()} reportes; iniciando k6.`)
  docker(['run', '--rm', '--add-host', 'host.docker.internal:host-gateway',
    '-v', `${resolve(root, 'tests/load')}:/scripts:ro`,
    '-e', 'BASE_URL=http://host.docker.internal:8484', '-e', `TOKEN=${bearer}`,
    '-e', `VUS=${process.env.VUS || 50}`, '-e', `DURATION=${process.env.DURATION || '2m'}`,
    'grafana/k6:0.54.0', 'run', '/scripts/analytics-api.js'])
} finally {
  server.close()
}
