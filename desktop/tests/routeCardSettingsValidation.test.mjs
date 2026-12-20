import assert from 'node:assert/strict'
import test from 'node:test'
import { initialDraft } from '../src/drafts.mjs'
import {
  buildRouteSettingsPayload,
  validateGmailSourceConfig,
  validateGoogleCalendarSourceConfig,
  validateNewConnectorDraft,
} from '../src/components/route-card/settingsValidation.mjs'

function makeRoute(overrides = {}) {
  return Object.assign(
    {
      route_id: 'personal',
      sources: ['gmail', 'googlecalendar'],
      poll_interval_sec: 600,
      daily_brief_time: '08:00',
      timezone: 'Asia/Seoul',
      settings: {
        source_configs: {
          phone_reminders: { max_results: 10 },
          stale_source: { foo: 1 },
        },
      },
    },
    overrides
  )
}

test('buildRouteSettingsPayload preserves Gmail empty max_results omission and Calendar required max_results', () => {
  const route = makeRoute()
  const draft = initialDraft(route)
  // initialDraft sets gmailMaxResults to '' and gcalMaxResults to '20'
  assert.equal(draft.gmailMaxResults, '')
  assert.equal(draft.gcalMaxResults, '20')

  const result = buildRouteSettingsPayload(draft, route, ['gmail', 'googlecalendar', 'phone_reminders'])
  assert.equal(result.ok, true)
  assert.equal('max_results' in result.body.source_configs.gmail, false)
  assert.equal(result.body.source_configs.googlecalendar.max_results, 20)
  // Preserves allowed existing source_configs and drops stale_source
  assert.deepEqual(result.body.source_configs.phone_reminders, { max_results: 10 })
  assert.equal('stale_source' in result.body.source_configs, false)

  // Empty gcalMaxResults must fail closed (asymmetry vs Gmail)
  const emptyGcal = Object.assign({}, draft, { gcalMaxResults: '' })
  assert.deepEqual(validateGoogleCalendarSourceConfig(emptyGcal), {
    ok: false,
    error: 'Google Calendar max_results must be an integer between 1 and 100.',
  })

  // Explicit valid gmailMaxResults is included
  const withGmailMax = Object.assign({}, draft, { gmailMaxResults: '25' })
  const gmailOk = validateGmailSourceConfig(withGmailMax)
  assert.equal(gmailOk.ok, true)
  assert.equal(gmailOk.value.max_results, 25)
})

test('buildRouteSettingsPayload validates poll interval, timezone, triage timeout, model/provider, and rules', () => {
  const route = makeRoute()
  const baseDraft = initialDraft(route)

  assert.deepEqual(
    buildRouteSettingsPayload(Object.assign({}, baseDraft, { pollInterval: '-1' }), route, []),
    { ok: false, error: 'Poll interval must be a non-negative integer.' }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(Object.assign({}, baseDraft, { timezone: '   ' }), route, []),
    { ok: false, error: 'Timezone is required (IANA format, e.g. Asia/Tokyo or UTC).' }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(Object.assign({}, baseDraft, { triageTimeoutSec: '5' }), route, []),
    { ok: false, error: 'Triage timeout must be an integer between 10 and 1800 seconds.' }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(Object.assign({}, baseDraft, { triageModel: '-bad' }), route, []),
    { ok: false, error: 'Triage model must not start with "-".' }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(Object.assign({}, baseDraft, { triageProvider: '-bad' }), route, []),
    { ok: false, error: 'Triage provider must not start with "-".' }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(
      Object.assign({}, baseDraft, {
        autoActions: [{ id: '', title: '   ', enabled: true, sources: [], instruction: 'Do' }],
      }),
      route,
      []
    ),
    { ok: false, error: 'Auto-Action 1 requires a non-empty title.' }
  )
})

test('validateNewConnectorDraft rejects duplicates and invalid JSON params and normalizes defaults', () => {
  const existing = [{ name: 'Linear', tool: 'connectors__linear__LIST' }]
  assert.deepEqual(
    validateNewConnectorDraft({ name: ' linear ', tool: 't', paramsText: '{}' }, existing),
    { ok: false, error: 'A custom connector named "linear" already exists.' }
  )
  const badJson = validateNewConnectorDraft(
    { name: 'GitHub', tool: 'connectors__github__LIST', paramsText: '{not-json}' },
    existing
  )
  assert.equal(badJson.ok, false)
  assert.match(badJson.error, /Connector params/)

  const ok = validateNewConnectorDraft(
    {
      name: ' GitHub ',
      tool: ' connectors__github__LIST ',
      paramsText: '{"state":"open"}',
      items_path: ' data.items ',
      id_field: '',
      title_field: '',
      timestamp_field: ' updated_at ',
      snippet_field: '',
    },
    existing
  )
  assert.equal(ok.ok, true)
  assert.equal(ok.value.name, 'GitHub')
  assert.equal(ok.value.id_field, 'id')
  assert.equal(ok.value.title_field, 'title')
  assert.equal(ok.value.items_path, 'data.items')
})
