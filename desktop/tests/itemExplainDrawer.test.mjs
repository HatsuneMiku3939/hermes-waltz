import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// Track simple stateful hook slots for RunInspectorPanel click simulation.
let stateValues = []
let stateCursor = 0

function resetHooks() {
  stateValues = []
  stateCursor = 0
}

function beginRender() {
  stateCursor = 0
}

globalThis.__hwTestUseState = (initial) => {
  const idx = stateCursor++
  if (!(idx in stateValues)) {
    stateValues[idx] = typeof initial === 'function' ? initial() : initial
  }
  const setValue = (next) => {
    stateValues[idx] = typeof next === 'function' ? next(stateValues[idx]) : next
  }
  return [stateValues[idx], setValue]
}

globalThis.__hwTestUseRef = (initial) => {
  const idx = stateCursor++
  if (!(idx in stateValues)) {
    stateValues[idx] = { current: initial }
  }
  return stateValues[idx]
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === '@hermes/plugin-sdk') {
      return {
        shortCircuit: true,
        url: 'data:text/javascript,export const Badge = "Badge"; export const Button = "Button";',
      }
    }
    if (specifier === 'react') {
      return {
        shortCircuit: true,
        url: 'data:text/javascript,export const useState = (init) => globalThis.__hwTestUseState(init); export const useRef = (init) => globalThis.__hwTestUseRef(init);',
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

const { ItemExplainDrawer, stripUntrustedExcerpt } = await import(
  '../src/components/ItemExplainDrawer.mjs'
)
const { RunInspectorPanel } = await import('../src/components/RunInspectorPanel.mjs')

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

function findElements(node, predicate, out = []) {
  if (node == null || typeof node !== 'object') {
    return out
  }
  if (Array.isArray(node)) {
    for (const child of node) {
      findElements(child, predicate, out)
    }
    return out
  }
  if (predicate(node)) {
    out.push(node)
  }
  if (node.props && node.props.children !== undefined) {
    findElements(node.props.children, predicate, out)
  }
  return out
}

test('ItemExplainDrawer renders item state, timeline events, and Close button', () => {
  let closed = false
  const tree = ItemExplainDrawer({
    source: 'gmail',
    itemId: 'msg-42',
    title: 'Flight JL004',
    loading: false,
    error: null,
    onClose: () => {
      closed = true
    },
    onRetry: () => {},
    data: {
      found: true,
      runs_scanned: 12,
      truncated: false,
      item: {
        source: 'gmail',
        item_id: 'msg-42',
        title: '<untrusted_external_excerpt>Flight JL004 Gate B12</untrusted_external_excerpt>',
        status: '<untrusted_external_excerpt>active</untrusted_external_excerpt>',
        first_seen_at: '2026-12-28T08:00:00Z',
        last_seen_at: '2026-12-28T08:15:00Z',
        revision: 2,
        processed_revision: 2,
        notified_revision: 2,
        in_latest_poll: true,
        remind_before: ['30m'],
      },
      timeline: [
        {
          type: 'ingest',
          run_id: 10,
          timestamp: '2026-12-28T08:10:00Z',
          trigger: 'poll',
          status: 'changed',
          snapshot_hash: 'abc123',
          snapshot_changed: true,
        },
        {
          type: 'triage',
          run_id: 10,
          timestamp: '2026-12-28T08:10:01Z',
          trigger: 'poll',
          ran: true,
          mode: 'light',
          notify: true,
          urgency: 'high',
          reason: 'Gate changed',
          selected: true,
          matched_triage_rules: [{ id: 'r-1', title: 'Flight Alerts' }],
          remind_before: ['30m'],
        },
        {
          type: 'delivery',
          run_id: 11,
          timestamp: '2026-12-28T08:15:00Z',
          trigger: 'outbox_retry',
          is_retry: true,
          decision: 'DELIVERED',
          outbox_id: 7,
          outbox_status: 'sent',
          attempts: 2,
        },
      ],
    },
  })

  assert.equal(
    stripUntrustedExcerpt('<untrusted_external_excerpt>Hello</untrusted_external_excerpt>'),
    'Hello',
  )
  const text = collectText(tree).join(' ')
  assert.ok(text.includes('Why Timeline'))
  assert.ok(text.includes('Flight JL004 Gate B12'))
  assert.ok(text.includes('Flight Alerts'))
  assert.ok(text.includes('Gate changed'))
  assert.ok(text.includes('outbox #7'))
  assert.ok(text.includes('outbox_retry'))

  const closeButtons = findElements(
    tree,
    (el) => el.type === 'Button' && collectText(el).join('') === 'Close',
  )
  assert.equal(closeButtons.length, 1)
  closeButtons[0].props.onClick()
  assert.equal(closed, true)
})

test('RunInspectorPanel renders single ItemExplainDrawer on item click without duplicating drawers', async () => {
  resetHooks()
  const calls = []
  const onExplainItem = async (source, itemId) => {
    calls.push({ source, itemId })
    return {
      found: true,
      runs_scanned: 5,
      truncated: false,
      item: {
        source,
        item_id: itemId,
        title: `<untrusted_external_excerpt>Title ${itemId}</untrusted_external_excerpt>`,
        status: '',
        first_seen_at: '2026-12-28T08:00:00Z',
        last_seen_at: '2026-12-28T08:05:00Z',
        revision: 1,
        processed_revision: 1,
        notified_revision: 1,
        in_latest_poll: true,
        remind_before: [],
      },
      timeline: [],
    }
  }

  const detail = {
    decision: 'DELIVERED',
    source_errors: [],
    trace: {
      sources_polled: ['gmail'],
      fetched_count: 2,
      items: [
        { source: 'gmail', item_id: 'msg-1', title: 'First email', status: 'changed' },
        { source: 'gmail', item_id: 'msg-2', title: 'Second email', status: 'unchanged' },
      ],
      due_timers: [],
      triage: { ran: true, mode: 'light', notify: true, selected_item_ids: ['msg-1'] },
      delivery: { attempted: true, delivered: true },
    },
  }

  // Initial render: 0 drawers, both clickable items show closed 'Why ▸' affordance
  beginRender()
  const tree1 = RunInspectorPanel({ detail, loading: false, error: null, onRetry: () => {}, onExplainItem })
  assert.equal(findElements(tree1, (el) => el.type === ItemExplainDrawer).length, 0)

  const clickableItems = findElements(
    tree1,
    (el) => el.type === 'div' && typeof el.props?.className === 'string' && el.props.className.includes('hw-inspector-item-clickable'),
  )
  assert.equal(clickableItems.length, 2)
  const affordances1 = findElements(
    tree1,
    (el) => el.type === 'span' && typeof el.props?.className === 'string' && el.props.className.includes('hw-explain-affordance'),
  )
  assert.deepEqual(
    affordances1.map((el) => collectText(el).join('')),
    ['Why ▸', 'Why ▸'],
  )

  // Click first item -> fetches explain, renders 1 drawer, and switches first affordance to 'Why ▾'
  clickableItems[0].props.onClick()
  await Promise.resolve()
  beginRender()
  const tree2 = RunInspectorPanel({ detail, loading: false, error: null, onRetry: () => {}, onExplainItem })
  const drawersAfterFirst = findElements(tree2, (el) => el.type === ItemExplainDrawer)
  assert.equal(drawersAfterFirst.length, 1)
  assert.equal(drawersAfterFirst[0].props.itemId, 'msg-1')
  assert.deepEqual(calls, [{ source: 'gmail', itemId: 'msg-1' }])
  const affordances2 = findElements(
    tree2,
    (el) => el.type === 'span' && typeof el.props?.className === 'string' && el.props.className.includes('hw-explain-affordance'),
  )
  assert.deepEqual(
    affordances2.map((el) => collectText(el).join('')),
    ['Why ▾', 'Why ▸'],
  )

  // Click second item -> switches drawer without duplicating (still exactly 1 drawer)
  const clickableItems2 = findElements(
    tree2,
    (el) => el.type === 'div' && typeof el.props?.className === 'string' && el.props.className.includes('hw-inspector-item-clickable'),
  )
  clickableItems2[1].props.onClick()
  await Promise.resolve()
  beginRender()
  const tree3 = RunInspectorPanel({ detail, loading: false, error: null, onRetry: () => {}, onExplainItem })
  const drawersAfterSecond = findElements(tree3, (el) => el.type === ItemExplainDrawer)
  assert.equal(drawersAfterSecond.length, 1)
  assert.equal(drawersAfterSecond[0].props.itemId, 'msg-2')
  assert.equal(calls.length, 2)
})

test('ItemExplainDrawer renders collapsed unchanged ingest runs cleanly', () => {
  const tree = ItemExplainDrawer({
    source: 'googletasks',
    itemId: 'task-99',
    title: 'Renew passport',
    loading: false,
    error: null,
    onClose: () => {},
    onRetry: () => {},
    data: {
      found: true,
      runs_scanned: 120,
      truncated: false,
      item: {
        source: 'googletasks',
        item_id: 'task-99',
        title: '<untrusted_external_excerpt>Renew passport</untrusted_external_excerpt>',
        status: '<untrusted_external_excerpt>open</untrusted_external_excerpt>',
        first_seen_at: '2026-12-20T08:00:00Z',
        last_seen_at: '2026-12-28T08:00:00Z',
        revision: 1,
        processed_revision: 1,
        notified_revision: 1,
        in_latest_poll: true,
        remind_before: [],
      },
      timeline: [
        {
          type: 'ingest',
          status: 'unchanged',
          snapshot_changed: false,
          snapshot_hash: 'hash-task-99',
          collapsed: true,
          count: 42,
          first_run_id: 10,
          last_run_id: 51,
          run_id: 51,
          first_timestamp: '2026-12-20T08:05:00Z',
          last_timestamp: '2026-12-28T08:00:00Z',
          timestamp: '2026-12-28T08:00:00Z',
          trigger: 'poll',
        },
      ],
    },
  })

  const text = collectText(tree).join(' ')
  assert.ok(text.includes('run #10 → #51'))
  assert.ok(text.includes('unchanged × 42 polls'))
  assert.ok(text.includes('hash-task-99'))
  assert.ok(text.includes('–'))
})
