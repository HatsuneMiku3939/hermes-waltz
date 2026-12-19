import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..', '..')
const PLUGIN_JS_PATH = path.join(REPO_ROOT, 'desktop', 'plugin.js')

const ALLOWED_SPECIFIERS = new Set([
  '@hermes/plugin-sdk',
  'react',
  'react/jsx-runtime',
])

test('desktop/plugin.js passes Node ESM syntax check', () => {
  const source = fs.readFileSync(PLUGIN_JS_PATH, 'utf8')
  execFileSync(process.execPath, ['--input-type=module', '--check'], {
    input: source,
    stdio: ['pipe', 'pipe', 'pipe'],
  })
})

test('desktop/plugin.js imports only the three allowed Hermes specifiers', () => {
  const source = fs.readFileSync(PLUGIN_JS_PATH, 'utf8')
  const importRegex = /^\s*import\s+[\s\S]*?\s+from\s+['"]([^'"]+)['"]/gm
  const found = []
  for (const match of source.matchAll(importRegex)) {
    found.push(match[1])
  }
  assert.deepEqual(
    new Set(found),
    ALLOWED_SPECIFIERS,
    `Unexpected import specifiers: ${found.join(', ')}`,
  )
})

test('desktop/plugin.js contains zero hardcoded hex or rgb color literals', () => {
  const source = fs.readFileSync(PLUGIN_JS_PATH, 'utf8')
  const hexMatch = source.match(/#[0-9a-fA-F]{3,8}\b/)
  assert.equal(hexMatch, null, `Found hardcoded hex color literal: ${hexMatch?.[0]}`)
  const rgbMatch = source.match(/\brgba?\s*\(/i)
  assert.equal(rgbMatch, null, `Found hardcoded rgb/rgba color literal: ${rgbMatch?.[0]}`)
})

test('desktop/plugin.js exports default plugin descriptor with required areas', () => {
  const source = fs.readFileSync(PLUGIN_JS_PATH, 'utf8')
  assert.match(source, /export default\s*\{/)
  assert.match(source, /SIDEBAR_NAV_AREA/)
  assert.match(source, /ROUTES_AREA/)
  assert.match(source, /PALETTE_AREA/)
})
