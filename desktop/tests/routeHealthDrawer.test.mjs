import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// Stub external Hermes SDK and React JSX runtime so the ESM component can be imported in Node.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === '@hermes/plugin-sdk') {
      return {
        shortCircuit: true,
        url: 'data:text/javascript,export const Badge = "Badge"; export const Button = "Button"; export const Checkbox = "Checkbox"; export const Input = "Input"; export const Textarea = "Textarea";',
      }
    }
    if (specifier === 'react') {
      return {
        shortCircuit: true,
        url: 'data:text/javascript,export const useState = (init) => [init, () => {}]; export const useCallback = (fn) => fn; export const useRef = (init) => ({ current: init });',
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

const { RouteHealthDrawer, RouteHealthPill } = await import(
  '../src/components/route-card/RouteHealthDrawer.mjs'
)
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

test('RouteHealthPill renders clickable pill with expected label and aria-expanded', () => {
  let toggled = false
  const tree = RouteHealthPill({
    health: {
      status: 'unhealthy',
      summary: '1 error: WORKSPACE_DIR_MISSING',
      checks: [
        { code: 'WORKSPACE_DIR_MISSING', status: 'error', message: 'Missing dir', details: {} },
      ],
    },
    open: true,
    onToggle: () => {
      toggled = true
    },
  })

  assert.equal(tree.type, 'button')
  assert.equal(tree.props['aria-expanded'], true)
  assert.ok(tree.props.className.includes('hw-health-pill-unhealthy'))
  assert.ok(collectText(tree).join(' ').includes('Unhealthy (1)'))
  tree.props.onClick()
  assert.equal(toggled, true)
})

test('RouteHealthDrawer renders all checks and wires Refresh button', () => {
  let refreshed = false
  const tree = RouteHealthDrawer({
    health: {
      status: 'degraded',
      summary: '1 warning: SOURCE_CONSECUTIVE_ERRORS',
      checked_at: '2027-01-02T10:00:00+00:00',
      checks: [
        {
          code: 'SCHEDULER_STALLED',
          status: 'ok',
          message: 'Scheduler heartbeat is active.',
          details: { mode: 'heartbeat', age_sec: 12, threshold_sec: 300 },
        },
        {
          code: 'SOURCE_CONSECUTIVE_ERRORS',
          status: 'warning',
          message: 'Source(s) failing in 3 consecutive polls: gmail.',
          details: { failing_sources: ['gmail'] },
        },
      ],
    },
    loading: false,
    error: null,
    onRefresh: () => {
      refreshed = true
    },
  })

  const text = collectText(tree).join(' ')
  assert.ok(text.includes('Health Diagnostics'))
  assert.ok(text.includes('SCHEDULER_STALLED'))
  assert.ok(text.includes('SOURCE_CONSECUTIVE_ERRORS'))
  assert.ok(text.includes('failing=gmail'))

  const headChildren = tree.props.children[0].props.children
  const refreshBtn = headChildren[1]
  assert.equal(refreshBtn.type, 'Button')
  refreshBtn.props.onClick()
  assert.equal(refreshed, true)
})

function countElementType(node, targetType) {
  if (node == null || typeof node === 'boolean' || typeof node === 'string' || typeof node === 'number') {
    return 0
  }
  if (Array.isArray(node)) {
    return node.reduce((sum, item) => sum + countElementType(item, targetType), 0)
  }
  if (typeof node === 'object') {
    const selfCount = node.type === targetType ? 1 : 0
    return selfCount + countElementType(node.props?.children, targetType)
  }
  return 0
}

function makeHeaderProps(overrides = {}) {
  return {
    route: { route_id: 'personal', session_key: 'discord:dm:1', poll_interval_sec: 600 },
    routeId: 'personal',
    trackedCount: 2,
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
    stats24h: { runs: 0, delivers: 0, silent: 0 },
    stats7d: { runs: 0, delivers: 0, silent: 0 },
    pendingOutboxCount: 0,
    healthReport: { status: 'healthy', summary: 'All checks passed', checks: [] },
    healthOpen: false,
    healthLoading: false,
    healthError: null,
    onToggleHealth: () => {},
    onRefreshHealth: () => {},
    ...overrides,
  }
}

test('RouteHeaderSection renders RouteHealthDrawer exactly once when healthOpen is true', () => {
  const closedTree = RouteHeaderSection(makeHeaderProps({ healthOpen: false }))
  assert.equal(countElementType(closedTree, RouteHealthDrawer), 0)

  const openNoWarningTree = RouteHeaderSection(makeHeaderProps({ healthOpen: true }))
  assert.equal(countElementType(openNoWarningTree, RouteHealthDrawer), 1)

  const openWithWarningTree = RouteHeaderSection(
    makeHeaderProps({
      healthOpen: true,
      deliveryWarning: {
        badgeVariant: 'destructive',
        badgeLabel: 'Delivery unreachable',
        title: 'Delivery target unreachable',
        message: 'Consecutive delivery failures.',
        metaParts: ['3 failures'],
        prompt: 'Bind personal route here',
        awaitingVerification: false,
      },
    }),
  )
  assert.equal(countElementType(openWithWarningTree, RouteHealthDrawer), 1)
})
