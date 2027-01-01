import assert from 'node:assert/strict'
import { register } from 'node:module'
import test from 'node:test'

// Stub external Hermes UI and React JSX runtime specifiers with zero external packages.
const LOADER_SOURCE = `
export async function resolve(specifier, context, nextResolve) {
  if (specifier === '@hermes/plugin-sdk' || specifier === 'react/jsx-runtime') {
    return { shortCircuit: true, url: 'stub:' + specifier }
  }
  return nextResolve(specifier, context)
}
export async function load(url, context, nextLoad) {
  if (url === 'stub:@hermes/plugin-sdk') {
    return {
      shortCircuit: true,
      format: 'module',
      source: 'export function Checkbox(p){return p}; export function Input(p){return p}; export function Textarea(p){return p};',
    }
  }
  if (url === 'stub:react/jsx-runtime') {
    return {
      shortCircuit: true,
      format: 'module',
      source: 'export const Fragment = Symbol.for("react.fragment"); export function jsx(type, props){return {type, props}}; export function jsxs(type, props){return {type, props}};',
    }
  }
  return nextLoad(url, context)
}
`
register(`data:text/javascript;base64,${Buffer.from(LOADER_SOURCE).toString('base64')}`)

const { Input } = await import('@hermes/plugin-sdk')
const { JsonObjectField } = await import('../src/components/route-card/JsonObjectField.mjs')
const { GmailSourceSubpanel } = await import(
  '../src/components/route-card/sources/GmailSourceSubpanel.mjs'
)
const { GoogleCalendarSourceSubpanel } = await import(
  '../src/components/route-card/sources/GoogleCalendarSourceSubpanel.mjs'
)
const { GoogleTasksSourceSubpanel } = await import(
  '../src/components/route-card/sources/GoogleTasksSourceSubpanel.mjs'
)
const { LinearSourceSubpanel } = await import(
  '../src/components/route-card/sources/LinearSourceSubpanel.mjs'
)
const { NotionSourceSubpanel } = await import(
  '../src/components/route-card/sources/NotionSourceSubpanel.mjs'
)
const { initialDraft } = await import('../src/drafts.mjs')

function collectVNodes(node, out = []) {
  if (!node || typeof node !== 'object') {
    return out
  }
  if (Array.isArray(node)) {
    for (const child of node) {
      collectVNodes(child, out)
    }
    return out
  }
  out.push(node)
  if (
    typeof node.type === 'function' &&
    node.type !== Input &&
    node.type !== JsonObjectField &&
    node.type.name !== 'Checkbox' &&
    node.type.name !== 'Textarea'
  ) {
    collectVNodes(node.type(node.props), out)
  }
  if (node.props && node.props.children !== undefined) {
    collectVNodes(node.props.children, out)
  }
  return out
}

const SUBPANEL_CASES = [
  {
    name: 'GmailSourceSubpanel',
    Component: GmailSourceSubpanel,
    sourceLabel: 'Gmail',
    aliasKey: 'gmailConnectorAlias',
    pinnedKey: 'gmailConnectorAliasPinned',
    extraParamsKey: 'gmailExtraParams',
    extraParamsPlaceholder: '{"include_spam_trash": false}',
  },
  {
    name: 'GoogleCalendarSourceSubpanel',
    Component: GoogleCalendarSourceSubpanel,
    sourceLabel: 'Google Calendar',
    aliasKey: 'gcalConnectorAlias',
    pinnedKey: 'gcalConnectorAliasPinned',
    extraParamsKey: 'gcalExtraParams',
    extraParamsPlaceholder: '{"showDeleted": false}',
  },
  {
    name: 'GoogleTasksSourceSubpanel',
    Component: GoogleTasksSourceSubpanel,
    sourceLabel: 'Google Tasks',
    aliasKey: 'gtConnectorAlias',
    pinnedKey: 'gtConnectorAliasPinned',
    extraParamsKey: 'gtExtraParams',
    extraParamsPlaceholder: '{}',
  },
  {
    name: 'LinearSourceSubpanel',
    Component: LinearSourceSubpanel,
    sourceLabel: 'Linear',
    aliasKey: 'linearConnectorAlias',
    pinnedKey: 'linearConnectorAliasPinned',
    extraParamsKey: 'linearExtraParams',
    extraParamsPlaceholder: '{}',
  },
  {
    name: 'NotionSourceSubpanel',
    Component: NotionSourceSubpanel,
    sourceLabel: 'Notion',
    aliasKey: 'notionConnectorAlias',
    pinnedKey: 'notionConnectorAliasPinned',
    extraParamsKey: 'notionExtraParams',
    extraParamsPlaceholder: '{}',
  },
]

test('hosted source subpanels render unpinned/pinned connector_alias and JsonObjectField consistently', () => {
  const routeId = 'work-route'

  for (const spec of SUBPANEL_CASES) {
    // 1. Unpinned state
    const unpinnedUpdates = []
    const unpinnedDraft = {
      ...initialDraft({ route_id: routeId, sources: [], settings: { source_configs: {} } }),
      [spec.aliasKey]: 'team-acct',
      [spec.pinnedKey]: false,
      [spec.extraParamsKey]: '{"limit": 5}',
    }
    const unpinnedTree = spec.Component({
      routeId,
      draft: unpinnedDraft,
      updateDraft: (patch) => unpinnedUpdates.push(patch),
    })
    const unpinnedNodes = collectVNodes(unpinnedTree)

    const aliasLabelNode = unpinnedNodes.find(
      (n) =>
        n.type === 'span' &&
        n.props?.className === 'hw-label' &&
        n.props?.children === 'connector_alias (optional)'
    )
    assert.ok(aliasLabelNode, `${spec.name}: expected unpinned connector_alias label`)

    const aliasInput = unpinnedNodes.find(
      (n) =>
        n.type === Input &&
        n.props?.['aria-label'] === `${spec.sourceLabel} connector_alias for ${routeId}`
    )
    assert.ok(aliasInput, `${spec.name}: expected connector_alias Input`)
    assert.equal(aliasInput.props.type, 'text')
    assert.equal(aliasInput.props.placeholder, 'default account')
    assert.equal(aliasInput.props.value, 'team-acct')
    assert.equal(aliasInput.props.disabled, false)

    aliasInput.props.onChange({ target: { value: 'other-acct' } })
    assert.deepEqual(unpinnedUpdates[0], { [spec.aliasKey]: 'other-acct' })

    const extraParamsField = unpinnedNodes.find(
      (n) => n.type === JsonObjectField && n.props?.label === 'extra_params (JSON)'
    )
    assert.ok(extraParamsField, `${spec.name}: expected extra_params JsonObjectField`)
    assert.equal(extraParamsField.props.placeholder, spec.extraParamsPlaceholder)
    assert.equal(extraParamsField.props.value, '{"limit": 5}')
    assert.equal(extraParamsField.props.validationLabel, `${spec.sourceLabel} extra_params`)
    assert.equal(
      extraParamsField.props.ariaLabel,
      `${spec.sourceLabel} extra_params JSON for ${routeId}`
    )

    extraParamsField.props.onChange({ target: { value: '{"limit": 10}' } })
    assert.deepEqual(unpinnedUpdates[1], { [spec.extraParamsKey]: '{"limit": 10}' })

    // 2. Pinned state
    const pinnedDraft = {
      ...unpinnedDraft,
      [spec.pinnedKey]: true,
    }
    const pinnedTree = spec.Component({
      routeId,
      draft: pinnedDraft,
      updateDraft: () => {},
    })
    const pinnedNodes = collectVNodes(pinnedTree)

    const pinnedLabelNode = pinnedNodes.find(
      (n) =>
        n.type === 'span' &&
        n.props?.className === 'hw-label' &&
        n.props?.children === 'connector_alias (pinned to this route)'
    )
    assert.ok(pinnedLabelNode, `${spec.name}: expected pinned connector_alias label`)

    const pinnedInput = pinnedNodes.find(
      (n) =>
        n.type === Input &&
        n.props?.['aria-label'] === `${spec.sourceLabel} connector_alias for ${routeId}`
    )
    assert.ok(pinnedInput, `${spec.name}: expected pinned connector_alias Input`)
    assert.equal(pinnedInput.props.disabled, true)
  }
})
