import { spawnSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url))
const workflowPath = fileURLToPath(new URL('./huellamap-report-webhook.json', import.meta.url))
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
  console.error('Set LOCAL_N8N_WEBHOOK_SECRET (or N8N_WEBHOOK_SECRET) before importing the workflow.')
  process.exit(1)
}

const port = process.env.LOCAL_N8N_PORT || '5680'
const credentialFile = '/tmp/huellamap-n8n-credential.json'
const workflowFile = '/tmp/huellamap-n8n-workflow.json'
let temporaryDirectory = null

function docker(args, options = {}) {
  const result = spawnSync('docker', ['compose', '--profile', 'automation', ...args], {
    cwd: root,
    stdio: 'inherit',
    ...options,
  })
  if (result.error) throw result.error
  if (result.status !== 0) {
    throw new Error(`docker compose ${args.join(' ')} failed with exit code ${result.status}`)
  }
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
  throw new Error(`n8n did not become healthy on 127.0.0.1:${port} within ${timeoutMs} ms`)
}

try {
  console.log('Starting the local automation profile...')
  docker(['up', '-d', 'n8n'])
  await waitForN8n()

  temporaryDirectory = mkdtempSync(join(tmpdir(), 'huellamap-n8n-'))
  const localCredential = join(temporaryDirectory, 'credential.json')
  writeFileSync(localCredential, JSON.stringify([
    {
      id: 'huellamap-webhook-secret',
      name: 'HuellaMap Webhook Secret',
      type: 'httpHeaderAuth',
      data: { name: 'X-HuellaMap-Webhook-Secret', value: secret },
      nodesAccess: [],
    },
  ]), { mode: 0o600 })

  console.log('Importing the Header Auth credential...')
  docker(['cp', localCredential, `n8n:${credentialFile}`])
  docker(['exec', '-T', 'n8n', 'n8n', 'import:credentials', `--input=${credentialFile}`])

  console.log('Importing the versioned workflow...')
  docker(['cp', workflowPath, `n8n:${workflowFile}`])
  docker(['exec', '-T', 'n8n', 'n8n', 'import:workflow', `--input=${workflowFile}`])

  console.log('Activating the production webhook workflow...')
  docker(['exec', '-T', 'n8n', 'n8n', 'update:workflow',
    '--id=huellamap-report-automation', '--active=true'])

  docker(['exec', '-T', '-u', 'root', 'n8n', 'rm', '-f', credentialFile, workflowFile])
  console.log('Restarting n8n so the activated production webhook is registered...')
  docker(['restart', 'n8n'])
  await waitForN8n()

  console.log('')
  console.log(`PASS: workflow huellamap-report-automation is active.`)
  console.log(`Editor: http://127.0.0.1:${port}`)
  console.log('If automation is not enabled yet, set LOCAL_N8N_ENABLED=true and run:')
  console.log('  docker compose up -d --no-deps reports-service')
} catch (error) {
  console.error(`n8n import failed: ${error.message}`)
  process.exitCode = 1
} finally {
  if (temporaryDirectory) rmSync(temporaryDirectory, { recursive: true, force: true })
}
