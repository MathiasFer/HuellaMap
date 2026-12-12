// Runs the Maven wrapper of this service on any OS. Service-local so that adding Analytics does not
// edit the shared scripts/local-task.mjs (see docs/analytics-service.md, "Integración local").
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const service = fileURLToPath(new URL('../', import.meta.url))
const windows = process.platform === 'win32'
const goals = {
  build: ['-DskipTests', 'package'],
  'test-unit': ['test'],
  test: ['verify'],
}

const task = process.argv[2]
if (!goals[task]) {
  console.error('Tarea desconocida. Usa: build, test-unit o test.')
  process.exit(1)
}
const wrapper = windows ? [process.env.ComSpec || 'cmd.exe', '/d', '/c', 'mvnw.cmd'] : ['sh', './mvnw']
const result = spawnSync(wrapper[0], [...wrapper.slice(1), '-B', ...goals[task]], { cwd: service, stdio: 'inherit' })
if (result.error) {
  console.error(`No se pudo ejecutar Maven: ${result.error.message}`)
}
process.exit(result.status ?? 1)
