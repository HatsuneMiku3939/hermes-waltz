import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import { HEADER, MODULE_ORDER } from '../../scripts/build_desktop_plugin.mjs'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..', '..')
const SRC_ROOT = path.join(REPO_ROOT, 'desktop', 'src')
const PLUGIN_JS_PATH = path.join(REPO_ROOT, 'desktop', 'plugin.js')

const ALLOWED_SPECIFIERS = new Set([
  '@hermes/plugin-sdk',
  'react',
  'react/jsx-runtime',
])

function listMjsFiles(dir, base = dir) {
  const out = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...listMjsFiles(full, base))
    } else if (entry.isFile() && entry.name.endsWith('.mjs')) {
      out.push(path.relative(base, full).split(path.sep).join('/'))
    }
  }
  return out.sort()
}

function parseNamedImports(source, label = 'source') {
  const imports = []
  const re = /^\s*import\s+([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/gm
  for (const match of source.matchAll(re)) {
    const clause = match[1].trim()
    const specifier = match[2]
    assert.ok(
      clause.startsWith('{') && clause.endsWith('}'),
      `${label} uses unsupported non-named import '${clause}' from '${specifier}' ` +
        '(concatenation bundler only supports plain named imports)',
    )
    const names = clause
      .slice(1, -1)
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean)
    for (const part of names) {
      assert.ok(
        !/\bas\b/.test(part),
        `${label} uses aliased import '${part}' from '${specifier}' ` +
          '(concatenation bundler strips imports verbatim and cannot preserve aliases)',
      )
    }
    imports.push({ specifier, names })
  }
  return imports
}

function parseTopLevelExports(source) {
  const exported = new Set()
  const re = /^export\s+(?:const|let|var|async\s+function|function)\s+([A-Za-z_$][A-Za-z0-9_$]*)/gm
  for (const match of source.matchAll(re)) {
    exported.add(match[1])
  }
  return exported
}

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

test('desktop/src modules match MODULE_ORDER and resolve all stripped imports', () => {
  const diskFiles = listMjsFiles(SRC_ROOT)
  assert.deepEqual(
    [...MODULE_ORDER].sort(),
    diskFiles,
    'Every desktop/src/**/*.mjs file must be registered in build_desktop_plugin.mjs MODULE_ORDER',
  )

  const headerBindings = new Map()
  for (const { specifier, names } of parseNamedImports(HEADER)) {
    if (!headerBindings.has(specifier)) {
      headerBindings.set(specifier, new Set())
    }
    for (const name of names) {
      headerBindings.get(specifier).add(name)
    }
  }

  const exportsByModule = new Map()
  const orderIndex = new Map(MODULE_ORDER.map((rel, idx) => [rel, idx]))
  for (const relPath of MODULE_ORDER) {
    const raw = fs.readFileSync(path.join(SRC_ROOT, relPath), 'utf8')
    exportsByModule.set(relPath, parseTopLevelExports(raw))
  }

  for (const relPath of MODULE_ORDER) {
    const raw = fs.readFileSync(path.join(SRC_ROOT, relPath), 'utf8')
    const currentIdx = orderIndex.get(relPath)
    for (const { specifier, names } of parseNamedImports(raw, relPath)) {
      if (specifier.startsWith('.')) {
        const resolved = path
          .normalize(path.join(path.dirname(relPath), specifier))
          .split(path.sep)
          .join('/')
        assert.ok(
          orderIndex.has(resolved),
          `${relPath} imports '${specifier}' (resolved '${resolved}') which is not in MODULE_ORDER`,
        )
        assert.ok(
          orderIndex.get(resolved) < currentIdx,
          `${relPath} imports '${resolved}' which appears later in MODULE_ORDER`,
        )
        const targetExports = exportsByModule.get(resolved)
        for (const name of names) {
          assert.ok(
            targetExports.has(name),
            `${relPath} imports '${name}' from '${resolved}', but '${resolved}' does not export it`,
          )
        }
      } else {
        assert.ok(
          headerBindings.has(specifier),
          `${relPath} imports external specifier '${specifier}' missing from build_desktop_plugin.mjs HEADER`,
        )
        const allowedNames = headerBindings.get(specifier)
        for (const name of names) {
          assert.ok(
            allowedNames.has(name),
            `${relPath} imports '${name}' from '${specifier}' which is missing from HEADER`,
          )
        }
      }
    }
  }
})

test('desktop/tests keeps all .test.mjs files at top level so CI glob never skips them', () => {
  const testsRoot = path.join(REPO_ROOT, 'desktop', 'tests')
  const allTests = listMjsFiles(testsRoot).filter((rel) => rel.endsWith('.test.mjs'))
  const nested = allTests.filter((rel) => rel.includes('/'))
  assert.deepEqual(
    nested,
    [],
    `Nested JS test files would be skipped by CI's desktop/tests/*.test.mjs glob: ${nested.join(', ')}`,
  )
})

test('desktop/src/components modules stay within 800-LOC ceiling', () => {
  const MAX_COMPONENT_LOC = 800
  const componentsRoot = path.join(SRC_ROOT, 'components')
  const offenders = []
  for (const relPath of listMjsFiles(componentsRoot)) {
    const raw = fs.readFileSync(path.join(componentsRoot, relPath), 'utf8')
    const lineCount = raw === '' ? 0 : raw.replace(/\r?\n$/, '').split(/\r?\n/).length
    if (lineCount > MAX_COMPONENT_LOC) {
      offenders.push(`desktop/src/components/${relPath} (${lineCount} LOC)`)
    }
  }
  assert.deepEqual(
    offenders,
    [],
    `Frontend component modules exceed ${MAX_COMPONENT_LOC}-LOC ceiling: ${offenders.join(', ')}`,
  )
})
