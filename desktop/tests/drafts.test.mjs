import assert from 'node:assert/strict'
import test from 'node:test'
import {
  createEmptyAutoActionDraft,
  createEmptyTriageRuleDraft,
  emptyNewConnectorDraft,
  initialDraft,
  normalizeAutoActionDrafts,
  normalizeCustomSourceDrafts,
  normalizeModelOptions,
  normalizeTriageRuleDrafts,
} from '../src/drafts.mjs'

test('initialDraft builds normalized route draft with defaults', () => {
  const draft = initialDraft({
    route_id: 'personal',
    sources: ['Gmail', 'googlecalendar'],
    poll_interval_sec: 300,
    daily_brief_time: '08:00',
    timezone: 'Asia/Seoul',
    settings: {
      triage_mode: 'full',
      triage_timeout_sec: 120,
      source_configs: {
        gmail: { query: 'in:inbox', max_results: 15 },
      },
    },
  })
  assert.deepEqual(draft.sources, ['gmail', 'googlecalendar'])
  assert.equal(draft.pollInterval, '300')
  assert.equal(draft.dailyBriefTime, '08:00')
  assert.equal(draft.timezone, 'Asia/Seoul')
  assert.equal(draft.triageMode, 'full')
  assert.equal(draft.triageContextDetail, 'medium')
  assert.equal(draft.triageTimeoutSec, '120')
  assert.equal(draft.gmailQuery, 'in:inbox')
  assert.equal(draft.gmailMaxResults, '15')

  const highDraft = initialDraft({
    route_id: 'work',
    sources: [],
    settings: { triage_context_detail: ' HIGH ' },
  })
  assert.equal(highDraft.triageContextDetail, 'high')

  const invalidDraft = initialDraft({
    route_id: 'work',
    sources: [],
    settings: { triage_context_detail: 'extreme' },
  })
  assert.equal(invalidDraft.triageContextDetail, 'medium')
})

test('rule and custom source draft normalizers preserve valid entries and generate defaults', () => {
  const actions = normalizeAutoActionDrafts([
    { id: 'a1', title: 'Archive', instruction: 'Archive newsletters', sources: ['Gmail'] },
  ])
  assert.equal(actions.length, 1)
  assert.deepEqual(actions[0].sources, ['gmail'])

  const rules = normalizeTriageRuleDrafts([
    { title: 'VIP', instruction: 'Always wake for boss', enabled: true },
  ])
  assert.equal(rules.length, 1)
  assert.equal(rules[0].enabled, true)

  const custom = normalizeCustomSourceDrafts([
    { name: 'linear_issues', tool: 'list_issues', params: { limit: 10 } },
  ])
  assert.equal(custom.length, 1)
  assert.equal(custom[0].name, 'linear_issues')
  assert.equal(custom[0].id_field, 'id')
  assert.match(custom[0].paramsText, /"limit": 10/)

  assert.equal(createEmptyAutoActionDraft().enabled, true)
  assert.equal(createEmptyTriageRuleDraft().enabled, true)
  assert.equal(emptyNewConnectorDraft().id_field, 'id')
})

test('normalizeModelOptions handles null and prioritizes current authenticated providers', () => {
  const empty = normalizeModelOptions(null)
  assert.deepEqual(empty.registeredProviders, [])
  assert.equal(empty.defaultProvider, '')

  const parsed = normalizeModelOptions({
    provider: 'openai',
    model: 'gpt-4o-mini',
    providers: [
      { slug: 'unauth', name: 'Unauth', authenticated: false, models: ['x'] },
      {
        slug: 'anthropic',
        name: 'Anthropic',
        authenticated: true,
        models: ['claude-3', 'deprecated-1'],
        unavailable_models: ['deprecated-1'],
      },
      { slug: 'openai', name: 'OpenAI', is_current: true, models: ['gpt-4o-mini'] },
    ],
  })
  assert.equal(parsed.defaultProvider, 'openai')
  assert.equal(parsed.defaultModel, 'gpt-4o-mini')
  assert.equal(parsed.registeredProviders.length, 2)
  assert.equal(parsed.registeredProviders[0].slug, 'openai')
  assert.deepEqual(parsed.registeredProviders[1].models, ['claude-3'])
})
