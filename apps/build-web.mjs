#!/usr/bin/env node
// Builds the existing React frontend for a native wrapper. The web code is not copied or forked:
// only public build-time configuration (VITE_* values from apps/<app>/config/<target>.json) differs.
//
// Usage: node apps/build-web.mjs <android|desktop> <target> <outDir>
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const [app, target, outDir] = process.argv.slice(2)
if (!['android', 'desktop'].includes(app) || !target || !outDir) {
  console.error('Usage: node apps/build-web.mjs <android|desktop> <target> <outDir>')
  process.exit(2)
}

const appsDir = dirname(fileURLToPath(import.meta.url))
const frontendDir = resolve(appsDir, '..', 'frontend')
const configPath = resolve(appsDir, app, 'config', `${target}.json`)
const config = JSON.parse(readFileSync(configPath, 'utf8'))

// Public configuration only: refuse anything that looks like a credential.
const forbidden = /(secret|password|token|private|key)/i
for (const [name, value] of Object.entries(config.web ?? {})) {
  if (!name.startsWith('VITE_')) throw new Error(`${name}: only VITE_* public settings are allowed`)
  if (forbidden.test(name)) throw new Error(`${name}: credentials never belong in a client build`)
  if (typeof value !== 'string') throw new Error(`${name}: must be a string`)
  if (/^http:\/\//i.test(value) && !/^http:\/\/127\.0\.0\.1:49152\//.test(value)) {
    throw new Error(`${name}: plain HTTP is not allowed (${value})`)
  }
}

const env = { ...process.env, ...config.web, VITE_PLATFORM: app }
const bin = (relative) => resolve(frontendDir, 'node_modules', relative)
const run = (script, args) => {
  // Node runs the tools directly: no shell, so no argument is ever interpreted by one.
  const result = spawnSync(process.execPath, [bin(script), ...args], { cwd: frontendDir, env, stdio: 'inherit' })
  if (result.status !== 0) process.exit(result.status ?? 1)
}

run('typescript/bin/tsc', ['-b', '--pretty', 'false'])
run('vite/bin/vite.js', ['build', '--outDir', resolve(outDir), '--emptyOutDir'])
console.log(`Built the ${app} web bundle for ${target} into ${resolve(outDir)}`)
