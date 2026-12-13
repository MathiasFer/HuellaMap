#!/usr/bin/env node
// Runs the Gradle wrapper of the generated Android project on any OS.
import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const androidDir = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'android')
const tasks = process.argv.slice(2)
if (!tasks.every((task) => /^[A-Za-z:]+$/.test(task))) {
  console.error('Only Gradle task names are accepted.')
  process.exit(2)
}
const [command, args] = process.platform === 'win32'
  ? [process.env.ComSpec || 'cmd.exe', ['/d', '/c', resolve(androidDir, 'gradlew.bat'), ...tasks, '--no-daemon', '--stacktrace']]
  : ['./gradlew', [...tasks, '--no-daemon', '--stacktrace']]
const result = spawnSync(command, args, { cwd: androidDir, stdio: 'inherit' })
process.exit(result.status ?? 1)
