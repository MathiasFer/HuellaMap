import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const windows = process.platform === 'win32'
const python = windows ? ['py', '-3'] : ['python3']

function run([command, ...args], options = {}) {
  const result = spawnSync(command, args, { cwd: root, stdio: 'inherit', ...options })
  if (result.error) {
    console.error(`No se pudo ejecutar ${command}: ${result.error.message}`)
  }
  process.exitCode = result.status ?? 1
}

function localPort(name, defaultPort) {
  const value = process.env[name] || defaultPort
  if (!/^\d{1,5}$/.test(value) || Number(value) < 1 || Number(value) > 65535) {
    throw new Error('Puerto local inválido: ' + name)
  }
  return value
}

const task = process.argv[2]
switch (task) {
  case 'reports-build':
  case 'reports-test': {
    const wrapper = windows
      ? [process.env.ComSpec || 'cmd.exe', '/d', '/c', 'mvnw.cmd']
      : ['sh', './mvnw']
    const goal = task === 'reports-test' ? ['verify'] : ['-DskipTests', 'package']
    run([...wrapper, '-B', ...goal], { cwd: resolve(root, 'services/reports-service') })
    break
  }
  case 'identity-realm-test':
    run([...python, 'tests/identity/test_realm_config.py'])
    break
  case 'identity-integration':
    run([...(windows ? ['wsl.exe', '--'] : []), 'bash', 'tests/identity/run-integration.sh'])
    break
  case 'reports-e2e': {
    const envFile = resolve(root, '.env')
    if (existsSync(envFile)) process.loadEnvFile(envFile)
    const settings = {
      IDENTITY_ISSUER: `http://127.0.0.1:${localPort('LOCAL_IDENTITY_PORT', '8181')}/auth/realms/huellamap`,
      E2E_API_BASE_URL: `http://127.0.0.1:${localPort('LOCAL_REPORTS_PORT', '8282')}`,
      IDENTITY_CLIENT_ID: 'huellamap-desktop',
      IDENTITY_REDIRECT_URI: 'http://127.0.0.1:49152/oauth/callback',
      IDENTITY_FORWARD_HEADERS: 'false',
      PYTHONDONTWRITEBYTECODE: '1',
    }
    if (windows) {
      const assignments = Object.entries(settings).map(([key, value]) => key + '=' + value)
      run(['wsl.exe', '--', 'env', ...assignments, 'python3', 'tests/e2e/test_reports_api_e2e.py'])
    } else {
      run([...python, 'tests/e2e/test_reports_api_e2e.py'], { env: { ...process.env, ...settings } })
    }
    break
  }
  default:
    console.error('Tarea local desconocida.')
    process.exitCode = 1
}
