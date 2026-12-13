// Reproducible local provisioning of the HuellaMap automation workflow:
//   1. starts n8n-db and n8n (automation profile),
//   2. applies the idempotent automation schema and sets the workflow role password,
//   3. imports the JWT and database credentials with fixed IDs,
//   4. imports and activates the versioned workflow and restarts n8n to register the webhook,
//   5. verifies that an unauthenticated request is rejected before any execution.
//
// Secrets are read from the environment or the ignored root .env, written only to a 0600
// temporary file that is copied into the container and deleted, and never printed.
//
// Optional: N8N_COMPOSE_FILE and N8N_COMPOSE_PROJECT select an isolated stack (used by tests);
// LOCAL_N8N_PORT is the loopback port of that stack's n8n (default 5680 for the root stack).
import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { DB_CREDENTIAL, JWT_CREDENTIAL, WEBHOOK_PATH, WORKFLOW_ID } from './build-workflow.mjs'

const root = fileURLToPath(new URL('../../', import.meta.url))
const workflowPath = fileURLToPath(new URL('./huellamap-report-webhook.json', import.meta.url))
const envFile = resolve(root, '.env')
if (existsSync(envFile) && !process.env.N8N_COMPOSE_PROJECT) {
  try {
    process.loadEnvFile(envFile)
  } catch (error) {
    console.warn(`Could not load ${envFile}: ${error.message}`)
  }
}

const secret = process.env.LOCAL_N8N_WEBHOOK_SECRET || process.env.N8N_WEBHOOK_SECRET || ''
const automationPassword = process.env.N8N_AUTOMATION_DB_PASSWORD || ''
if (secret.trim().length < 32) {
  console.error('Set LOCAL_N8N_WEBHOOK_SECRET (or N8N_WEBHOOK_SECRET) to at least 32 random characters.')
  process.exit(1)
}
if (automationPassword.length < 16) {
  console.error('Set N8N_AUTOMATION_DB_PASSWORD (at least 16 random characters) before importing.')
  process.exit(1)
}

const port = process.env.LOCAL_N8N_PORT || '5680'
const composeArgs = ['compose', '--profile', 'automation']
if (process.env.N8N_COMPOSE_FILE) composeArgs.push('-f', process.env.N8N_COMPOSE_FILE)
if (process.env.N8N_COMPOSE_PROJECT) composeArgs.push('-p', process.env.N8N_COMPOSE_PROJECT)
const credentialFile = '/tmp/huellamap-n8n-credentials.json'
const workflowFile = '/tmp/huellamap-n8n-workflow.json'
let temporaryDirectory = null

function docker(args, options = {}) {
  const result = spawnSync('docker', [...composeArgs, ...args], { cwd: root, stdio: 'inherit', ...options })
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`docker compose ${args.slice(0, 3).join(' ')} failed with exit code ${result.status}`)
  }
  return result
}

async function waitForReadiness(timeoutMs = 180_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/healthz/readiness`)
      if (response.ok) return
    } catch {
      // n8n is still starting.
    }
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 2000))
  }
  throw new Error(`n8n did not become ready on 127.0.0.1:${port} within ${timeoutMs} ms`)
}

const roleSql = `\\getenv automation_password N8N_AUTOMATION_DB_PASSWORD
ALTER ROLE automation_workflow LOGIN PASSWORD :'automation_password' CONNECTION LIMIT 20;
GRANT CONNECT ON DATABASE n8n TO automation_workflow;
`

try {
  console.log('Starting the automation profile (n8n-db, n8n)...')
  docker(['up', '-d', '--wait', 'n8n-db', 'n8n'])

  console.log('Applying the automation schema...')
  docker(['exec', '-T', 'n8n-db', 'psql', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'n8n_admin', '-d', 'n8n',
    '-f', '/automation-db/automation-schema.sql'])
  docker(['exec', '-T', 'n8n-db', 'psql', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'n8n_admin', '-d', 'n8n'],
    { input: roleSql, stdio: ['pipe', 'inherit', 'inherit'] })

  temporaryDirectory = mkdtempSync(join(tmpdir(), 'huellamap-n8n-'))
  const localCredential = join(temporaryDirectory, 'credentials.json')
  writeFileSync(localCredential, JSON.stringify([
    {
      ...JWT_CREDENTIAL,
      type: 'jwtAuth',
      data: { keyType: 'passphrase', secret, algorithm: 'HS256' },
    },
    {
      ...DB_CREDENTIAL,
      type: 'postgres',
      data: {
        host: 'n8n-db', port: 5432, database: 'n8n', user: 'automation_workflow',
        password: automationPassword, ssl: 'disable', maxConnections: 10,
      },
    },
  ]), { mode: 0o600 })

  console.log('Importing the JWT and database credentials...')
  try {
    docker(['cp', localCredential, `n8n:${credentialFile}`])
    // docker cp keeps the host UID; the file stays 0600 but must belong to the n8n user (node).
    docker(['exec', '-T', '-u', 'root', 'n8n', 'chown', 'node:node', credentialFile])
    docker(['exec', '-T', 'n8n', 'n8n', 'import:credentials', `--input=${credentialFile}`])
  } finally {
    spawnSync('docker', [...composeArgs, 'exec', '-T', '-u', 'root', 'n8n', 'rm', '-f', credentialFile],
      { cwd: root, stdio: 'ignore' })
  }

  console.log('Importing and activating the versioned workflow...')
  docker(['cp', workflowPath, `n8n:${workflowFile}`])
  docker(['exec', '-T', 'n8n', 'n8n', 'import:workflow', `--input=${workflowFile}`])
  docker(['exec', '-T', 'n8n', 'n8n', 'update:workflow', `--id=${WORKFLOW_ID}`, '--active=true'])
  docker(['exec', '-T', '-u', 'root', 'n8n', 'rm', '-f', workflowFile])

  console.log('Restarting n8n so the production webhook is registered...')
  docker(['restart', 'n8n'])
  await waitForReadiness()

  // Readiness precedes workflow activation by a few seconds; wait until the webhook is registered.
  let probe
  const registrationDeadline = Date.now() + 60_000
  do {
    probe = await fetch(`http://127.0.0.1:${port}/webhook/${WEBHOOK_PATH}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    })
    if (probe.status !== 404) break
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 1000))
  } while (Date.now() < registrationDeadline)
  if (probe.status !== 401) {
    throw new Error(`unauthenticated probe expected HTTP 401 but got ${probe.status} (404 means inactive)`)
  }

  console.log('')
  console.log(`PASS: workflow ${WORKFLOW_ID} is active and rejects unauthenticated deliveries.`)
  console.log(`Editor: http://127.0.0.1:${port}`)
} catch (error) {
  console.error(`n8n import failed: ${error.message}`)
  process.exitCode = 1
} finally {
  if (temporaryDirectory) rmSync(temporaryDirectory, { recursive: true, force: true })
}
