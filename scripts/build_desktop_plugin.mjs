#!/usr/bin/env node
/**
 * Deterministically assemble modular desktop/src/*.mjs files into the single-file
 * desktop/plugin.js ESM bundle required by Hermes Desktop / Webapp.
 *
 * Zero third-party dependencies (Node built-in modules only).
 * Usage:
 *   node scripts/build_desktop_plugin.mjs          # write desktop/plugin.js
 *   node scripts/build_desktop_plugin.mjs --check  # exit 1 if desktop/plugin.js is out of sync
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..')
const SRC_ROOT = path.join(REPO_ROOT, 'desktop', 'src')
const OUTPUT_PATH = path.join(REPO_ROOT, 'desktop', 'plugin.js')

export const MODULE_ORDER = [
  'constants.mjs',
  'styles.mjs',
  'formatters.mjs',
  'drafts.mjs',
  'components/CollapsibleSection.mjs',
  'components/OperatorDocsPanel.mjs',
  'components/ItemExplainDrawer.mjs',
  'components/RunInspectorPanel.mjs',
  'components/route-card/ruleHelpers.mjs',
  'components/route-card/settingsValidation.mjs',
  'components/route-card/RuleListSection.mjs',
  'components/route-card/ScheduleDeliverySection.mjs',
  'components/route-card/CustomConnectorsSection.mjs',
  'components/route-card/JsonObjectField.mjs',
  'components/route-card/sources/HostedConnectorFooter.mjs',
  'components/route-card/sources/GoogleCalendarSourceSubpanel.mjs',
  'components/route-card/sources/GmailSourceSubpanel.mjs',
  'components/route-card/sources/GoogleTasksSourceSubpanel.mjs',
  'components/route-card/sources/LinearSourceSubpanel.mjs',
  'components/route-card/sources/NotionSourceSubpanel.mjs',
  'components/route-card/SourceConfigSection.mjs',
  'components/route-card/RouteBackupModal.mjs',
  'components/route-card/RouteHealthDrawer.mjs',
  'components/route-card/RouteStatusSection.mjs',
  'components/RouteCard.mjs',
  'components/WaltzPage.mjs',
  'index.mjs',
]

export const HEADER = `/**
 * Hermes Waltz - Native Hermes Gateway Webapp / Desktop sidebar plugin.
 *
 * GENERATED FILE - DO NOT EDIT DIRECTLY.
 * Edit modular sources under desktop/src/ and rebuild via:
 *   node scripts/build_desktop_plugin.mjs
 *
 * Uncompiled single-file ESM loaded directly by Hermes Desktop / Webapp.
 * Uses only the three allowed module specifiers, jsx()/jsxs() calls (no JSX
 * syntax), and Hermes CSS theme variables (zero hex or rgb literals).
 */

import {
  Badge,
  Button,
  Checkbox,
  Input,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  Switch,
  Textarea,
  host,
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'
`

function stripModuleImportsAndExports(source) {
  // Remove top-level static import statements (single-line or multi-line).
  let body = source.replace(/^import\s+[\s\S]*?\s+from\s+['"][^'"]+['"];?[ \t]*\n+/gm, '')
  // Strip top-level `export ` prefix on const/function/async function while keeping `export default`.
  body = body.replace(/^export\s+(?=(?:const|let|var|async\s+function|function)\b)/gm, '')
  return body.trim()
}

export function assembleDesktopPlugin() {
  const sections = [HEADER.trimEnd()]
  for (const relPath of MODULE_ORDER) {
    const absPath = path.join(SRC_ROOT, relPath)
    const raw = fs.readFileSync(absPath, 'utf8')
    const stripped = stripModuleImportsAndExports(raw)
    sections.push(`// --- ${relPath} ---\n\n${stripped}`)
  }
  return `${sections.join('\n\n')}\n`
}

const isCli =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)

if (isCli) {
  const checkOnly = process.argv.includes('--check')
  const assembled = assembleDesktopPlugin()
  if (checkOnly) {
    const existing = fs.existsSync(OUTPUT_PATH) ? fs.readFileSync(OUTPUT_PATH, 'utf8') : ''
    if (existing !== assembled) {
      console.error(
        'ERROR: desktop/plugin.js is out of sync with desktop/src/. ' +
          'Run `node scripts/build_desktop_plugin.mjs` and commit the updated file.',
      )
      process.exit(1)
    }
    console.log('desktop/plugin.js is up to date with desktop/src/.')
  } else {
    fs.writeFileSync(OUTPUT_PATH, assembled, 'utf8')
    console.log(`Wrote ${path.relative(REPO_ROOT, OUTPUT_PATH)} (${assembled.length} bytes).`)
  }
}
