import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// Stub external Hermes SDK and React JSX runtime so the ESM components can be imported in Node.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === '@hermes/plugin-sdk') {
      return {
        shortCircuit: true,
        url:
          'data:text/javascript,' +
          encodeURIComponent(
            'export const Badge = "Badge"; export const Button = "Button"; ' +
              'export const Checkbox = "Checkbox"; export const Input = "Input"; ' +
              'export const Textarea = "Textarea";',
          ),
      }
    }
    if (specifier === 'react') {
      return {
        shortCircuit: true,
        url:
          'data:text/javascript,' +
          encodeURIComponent(
            'export const useState = (init) => [typeof init === "function" ? init() : init, () => {}]; ' +
              'export const useCallback = (fn) => fn; ' +
              'export const useRef = (init) => ({ current: init });',
          ),
      }
    }
    if (specifier === 'react/jsx-runtime') {
      return {
        shortCircuit: true,
        url:
          'data:text/javascript,' +
          encodeURIComponent(
            'export const jsx = (type, props, key) => ({ type, props, key }); ' +
              'export const jsxs = (type, props, key) => ({ type, props, key });',
          ),
      }
    }
    return nextResolve(specifier, context)
  },
})

const {
  BackupPreviewView,
  RouteBackupModal,
  buildBackupFilename,
  formatBackupPayload,
  hasWorkspaceDirMismatch,
  summarizeDiffLines,
} = await import('../src/components/route-card/RouteBackupModal.mjs')
const { RouteHeaderSection } = await import(
  '../src/components/route-card/RouteStatusSection.mjs'
)

function collectText(node) {
  if (node == null || typeof node === 'boolean') {
    return []
  }
  if (typeof node === 'string' || typeof node === 'number') {
    return [String(node)]
  }
  if (Array.isArray(node)) {
    return node.flatMap(collectText)
  }
  if (typeof node === 'object' && node.props) {
    return collectText(node.props.children)
  }
  return []
}

function findNodes(node, predicate, out = []) {
  if (node == null || typeof node === 'boolean' || typeof node === 'string' || typeof node === 'number') {
    return out
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      findNodes(item, predicate, out)
    }
    return out
  }
  if (typeof node === 'object') {
    if (predicate(node)) {
      out.push(node)
    }
    findNodes(node.props?.children, predicate, out)
  }
  return out
}

test('buildBackupFilename and formatBackupPayload format export artifacts deterministically', () => {
  const filename = buildBackupFilename('personal/work', new Date('2027-01-02T03:04:05Z'))
  assert.equal(filename, 'waltz-personal-work-config-20270102.json')

  const payload = formatBackupPayload({ schema_version: 1, source_route_id: 'personal' })
  assert.ok(payload.endsWith('\n'))
  assert.deepEqual(JSON.parse(payload), { schema_version: 1, source_route_id: 'personal' })
})

test('BackupPreviewView renders structured diff, warnings, and WORKSPACE_DIR_MISMATCH toggle', () => {
  let toggledValue = null
  const preview = {
    ok: true,
    has_changes: true,
    diff: {
      changed_fields: ['sources', 'poll_interval_sec', 'settings.triage_instructions'],
      sources: { added: ['gmail'], removed: [] },
      triage_rules: {
        added: [{ id: 'tr-1', title: 'VIP' }],
        removed: [],
        modified: [],
        unchanged_count: 0,
      },
      auto_actions: { added: [], removed: [], modified: [], unchanged_count: 0 },
      custom_sources: { added: ['github-inbox'], removed: [], modified: [] },
      scalar_changes: {
        poll_interval_sec: { before: 600, after: 300 },
        'settings.triage_instructions': { changed: true, before_chars: 120, after_chars: 240 },
      },
    },
    warnings: [
      {
        code: 'WORKSPACE_DIR_MISMATCH',
        field: 'settings.workspace_dir',
        message: "Preserved local workspace_dir '/local/ws' instead of '/remote/ws'.",
      },
      {
        code: 'CONNECTOR_ALIAS_PRESERVED',
        field: 'settings.source_configs.gmail.connector_alias',
        message: "Preserved pinned connector_alias 'work-gmail'.",
      },
    ],
  }

  assert.equal(hasWorkspaceDirMismatch(preview.warnings), true)
  const lines = summarizeDiffLines(preview.diff)
  assert.ok(lines.some((line) => line.label === 'Sources added' && line.detail === 'gmail'))
  assert.ok(lines.some((line) => line.label === 'settings.triage_instructions' && line.detail.includes('120 → 240')))

  const tree = BackupPreviewView({
    preview,
    applyWorkspaceDir: false,
    onToggleWorkspaceDir: (next) => {
      toggledValue = next
    },
    loading: false,
  })

  const text = collectText(tree).join(' ')
  assert.ok(text.includes('WORKSPACE_DIR_MISMATCH'))
  assert.ok(text.includes('CONNECTOR_ALIAS_PRESERVED'))
  assert.ok(text.includes('Overwrite local workspace_dir with backup value'))
  assert.ok(text.includes('Planned Changes'))
  assert.ok(text.includes('VIP'))
  assert.ok(text.includes('github-inbox'))

  const checkboxes = findNodes(tree, (n) => n.type === 'Checkbox')
  assert.equal(checkboxes.length, 1)
  assert.equal(checkboxes[0].props.checked, false)
  checkboxes[0].props.onCheckedChange(true)
  assert.equal(toggledValue, true)
})

test('BackupPreviewView renders fallback line when has_changes is true and diffLines is empty', () => {
  const preview = {
    ok: true,
    has_changes: true,
    diff: {
      changed_fields: ['sources', 'settings.triage_rules'],
      sources: { added: [], removed: [] },
      triage_rules: { added: [], removed: [], modified: [], unchanged_count: 2 },
      auto_actions: { added: [], removed: [], modified: [], unchanged_count: 0 },
      custom_sources: { added: [], removed: [], modified: [] },
      scalar_changes: {},
    },
    warnings: [],
  }

  assert.deepEqual(summarizeDiffLines(preview.diff), [])
  const tree = BackupPreviewView({
    preview,
    applyWorkspaceDir: false,
    onToggleWorkspaceDir: () => {},
    loading: false,
  })
  assert.equal(findNodes(tree, (n) => n.type === 'ul').length, 0)
  const text = collectText(tree).join(' ')
  assert.ok(text.includes('Planned Changes'))
  assert.ok(text.includes('Order/structure updated in: sources, settings.triage_rules'))
})

test('RouteHeaderSection renders RouteBackupModal at most once when backupOpen is true', () => {
  const baseProps = {
    ctx: { rest: async () => ({}) },
    route: { route_id: 'personal', session_key: 'discord:dm:1', poll_interval_sec: 600 },
    routeId: 'personal',
    trackedCount: 1,
    activeTimersCount: 0,
    isDirty: false,
    pendingManualWake: false,
    routeSourceErrorsCount: 0,
    deliveryWarning: null,
    waking: false,
    saving: false,
    deleting: false,
    confirmingDelete: false,
    setConfirmingDelete: () => {},
    allExpanded: false,
    handleWakeNow: () => {},
    handleSaveSettings: () => {},
    handleToggleAllSections: () => {},
    handleDeleteRoute: () => {},
    wakeFeedback: null,
    saveFeedback: null,
    copiedRebindPrompt: false,
    handleCopyRebindPrompt: () => {},
    stats24h: null,
    stats7d: null,
    pendingOutboxCount: 0,
    healthReport: { status: 'healthy', summary: 'All checks passed', checks: [] },
    healthOpen: false,
    healthLoading: false,
    healthError: null,
    onToggleHealth: () => {},
    onRefreshHealth: () => {},
    exportingBackup: false,
    backupOpen: false,
    onExportBackup: () => {},
    onToggleBackup: () => {},
    onBackupApplied: () => {},
  }

  const closedTree = RouteHeaderSection(baseProps)
  assert.equal(findNodes(closedTree, (n) => n.type === RouteBackupModal).length, 0)
  const headerText = collectText(closedTree).join(' ')
  assert.ok(headerText.includes('Export JSON'))
  assert.ok(headerText.includes('Import JSON'))

  const openTree = RouteHeaderSection({ ...baseProps, backupOpen: true })
  assert.equal(findNodes(openTree, (n) => n.type === RouteBackupModal).length, 1)
})
