#!/usr/bin/env node
// Builds the shared web bundle for Windows and writes the main-process settings for one target.
// Usage: node scripts/prepare.mjs [target]   (default: qa)
import { spawnSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const target = process.argv[2] || 'qa'
const desktopDir = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const config = JSON.parse(readFileSync(resolve(desktopDir, 'config', `${target}.json`), 'utf8'))

for (const key of ['apiOrigin', 'issuer']) {
  if (!/^https:\/\//.test(config.main?.[key] ?? '')) throw new Error(`main.${key} must be an HTTPS URL`)
}
for (const key of ['searchBaseUrl', 'analyticsBaseUrl', 'mapBaseUrl', 'organizationBaseUrl']) {
  const value = config.main?.[key] ?? ''
  if (value && !/^https:\/\//.test(value)) throw new Error(`main.${key} must be empty or an HTTPS URL`)
}

const result = spawnSync(process.execPath, [resolve(desktopDir, '..', 'build-web.mjs'), 'desktop', target, resolve(desktopDir, 'build', 'web')], {
  stdio: 'inherit',
})
if (result.status !== 0) process.exit(result.status ?? 1)

mkdirSync(resolve(desktopDir, 'build'), { recursive: true })
writeFileSync(
  resolve(desktopDir, 'build', 'runtime-config.json'),
  `${JSON.stringify({ target, ...config.main }, null, 2)}\n`,
)
console.log(`Prepared the Windows app for ${target}`)
