import assert from 'node:assert/strict'
import test from 'node:test'
import {
  MAX_INSTRUCTIONS,
  MAX_TRIAGE_MODEL,
  MAX_TRIAGE_PROVIDER,
  MAX_TRIAGE_TIMEOUT_SEC,
  MAX_WORKSPACE_DIR,
  MIN_TRIAGE_TIMEOUT_SEC,
} from '../src/constants.mjs'
import { initialDraft } from '../src/drafts.mjs'
import {
  HOSTED_CONNECTOR_SOURCES,
  buildRouteSettingsPayload,
  validateGmailSourceConfig,
  validateGoogleCalendarSourceConfig,
  validateGoogleTasksSourceConfig,
  validateLinearSourceConfig,
  validateNewConnectorDraft,
  validateNotionSourceConfig,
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

test('built-in googletasks, linear, and notion validators enforce bounds and required database_ids', () => {
  const route = makeRoute({
    sources: ['googletasks', 'linear', 'notion'],
    settings: {
      source_configs: {
        googletasks: { due_lookahead_days: 7, tasklist_filter: ['Work', 'Personal'] },
        linear: { assignee_id: 'me', project_id: 'proj-1', exclude_completed: true },
        notion: {
          database_ids: ['260beeb0-57b4-80df-acc9-c3620f730dee'],
          status_property: 'Status',
          due_property: 'Due Date',
        },
      },
    },
  })
  const draft = initialDraft(route)
  assert.equal(draft.gtDueLookaheadDays, '7')
  assert.equal(draft.linearAssigneeId, 'me')
  assert.equal(draft.notionDatabaseIds, '260beeb0-57b4-80df-acc9-c3620f730dee')

  const okPayload = buildRouteSettingsPayload(draft, route, [
    'googlecalendar',
    'gmail',
    'googletasks',
    'linear',
    'notion',
  ])
  assert.equal(okPayload.ok, true)
  assert.deepEqual(okPayload.body.source_configs.googletasks.tasklist_filter, ['Work', 'Personal'])
  assert.equal(okPayload.body.source_configs.linear.project_id, 'proj-1')
  assert.deepEqual(okPayload.body.source_configs.notion.database_ids, [
    '260beeb0-57b4-80df-acc9-c3620f730dee',
  ])

  const missingDb = validateNotionSourceConfig(Object.assign({}, draft, { notionDatabaseIds: '  ' }))
  assert.equal(missingDb.ok, false)
  assert.match(missingDb.error, /database_ids/)

  const badDue = validateGoogleTasksSourceConfig(
    Object.assign({}, draft, { gtDueLookaheadDays: '400' })
  )
  assert.equal(badDue.ok, false)

  const badLinearMax = validateLinearSourceConfig(
    Object.assign({}, draft, { linearMaxResults: '101' })
  )
  assert.equal(badLinearMax.ok, false)
})

test('built-in source validators enforce max_refetch_per_poll bounds and extra_params JSON object rules', () => {
  const route = makeRoute({
    sources: ['gmail', 'googlecalendar', 'googletasks', 'linear', 'notion'],
    settings: {
      source_configs: {
        notion: {
          database_ids: ['260beeb0-57b4-80df-acc9-c3620f730dee'],
        },
      },
    },
  })
  const baseDraft = initialDraft(route)

  const cases = [
    {
      label: 'Gmail',
      validate: validateGmailSourceConfig,
      trackVanishedKey: 'gmailTrackVanished',
      maxRefetchKey: 'gmailMaxRefetchPerPoll',
      extraParamsKey: 'gmailExtraParams',
    },
    {
      label: 'Google Calendar',
      validate: validateGoogleCalendarSourceConfig,
      trackVanishedKey: 'gcalTrackVanished',
      maxRefetchKey: 'gcalMaxRefetchPerPoll',
      extraParamsKey: 'gcalExtraParams',
    },
    {
      label: 'Google Tasks',
      validate: validateGoogleTasksSourceConfig,
      trackVanishedKey: 'gtTrackVanished',
      maxRefetchKey: 'gtMaxRefetchPerPoll',
      extraParamsKey: 'gtExtraParams',
    },
    {
      label: 'Linear',
      validate: validateLinearSourceConfig,
      trackVanishedKey: 'linearTrackVanished',
      maxRefetchKey: 'linearMaxRefetchPerPoll',
      extraParamsKey: 'linearExtraParams',
    },
    {
      label: 'Notion',
      validate: validateNotionSourceConfig,
      trackVanishedKey: 'notionTrackVanished',
      maxRefetchKey: 'notionMaxRefetchPerPoll',
      extraParamsKey: 'notionExtraParams',
    },
  ]

  for (const entry of cases) {
    const valid = entry.validate(
      Object.assign({}, baseDraft, {
        [entry.trackVanishedKey]: true,
        [entry.maxRefetchKey]: '12',
        [entry.extraParamsKey]: '{"limit": 5}',
      })
    )
    assert.equal(valid.ok, true)
    assert.equal(valid.value.track_vanished, true)
    assert.equal(valid.value.max_refetch_per_poll, 12)
    assert.deepEqual(valid.value.extra_params, { limit: 5 })

    for (const invalidRefetch of ['0', '51', '']) {
      assert.deepEqual(
        entry.validate(Object.assign({}, baseDraft, { [entry.maxRefetchKey]: invalidRefetch })),
        {
          ok: false,
          error: `${entry.label} max_refetch_per_poll must be an integer between 1 and 50.`,
        }
      )
    }

    const syntaxErr = entry.validate(
      Object.assign({}, baseDraft, { [entry.extraParamsKey]: '{not-json}' })
    )
    assert.equal(syntaxErr.ok, false)
    assert.match(syntaxErr.error, new RegExp(`^${entry.label} extra_params has invalid JSON:`))

    assert.deepEqual(
      entry.validate(Object.assign({}, baseDraft, { [entry.extraParamsKey]: '[1, 2]' })),
      {
        ok: false,
        error: `${entry.label} extra_params must be a JSON object (for example {}).`,
      }
    )
  }
})

test('Notion lifecycle_map and custom_sources status_field/lifecycle_map survive Desktop UI round-trip', () => {
  const route = {
    route_id: 'work',
    sources: ['notion', 'gh_issues'],
    poll_interval_sec: 600,
    timezone: 'Asia/Tokyo',
    settings: {
      source_configs: {
        notion: {
          database_ids: ['12345678-1234-1234-1234-1234567890ab'],
          status_property: 'Status',
          lifecycle_map: { Done: 'completed', 완료: 'completed', "Won't Do": 'canceled' },
        },
      },
      custom_sources: [
        {
          name: 'gh_issues',
          kind: 'mcp',
          server: 'github',
          tool: 'list_issues',
          params: { state: 'all' },
          status_field: 'issue_state',
          lifecycle_map: { closed: 'completed' },
        },
      ],
    },
  }

  const draft = initialDraft(route)
  const built = buildRouteSettingsPayload(draft, route)
  assert.equal(built.ok, true)
  assert.deepEqual(built.body.source_configs.notion.lifecycle_map, {
    done: 'completed',
    완료: 'completed',
    "won't do": 'cancelled',
  })
  assert.equal(built.body.custom_sources[0].kind, 'mcp')
  assert.equal(built.body.custom_sources[0].server, 'github')
  assert.equal(built.body.custom_sources[0].status_field, 'issue_state')
  assert.deepEqual(built.body.custom_sources[0].lifecycle_map, { closed: 'completed' })

  const invalidVal = validateNotionSourceConfig({
    ...draft,
    notionLifecycleMap: '{"Done": "bogus"}',
  })
  assert.equal(invalidVal.ok, false)

  const protoVal = validateNotionSourceConfig({
    ...draft,
    notionLifecycleMap: '{"Done": "toString"}',
  })
  assert.equal(protoVal.ok, false)

  const dupKey = validateNotionSourceConfig({
    ...draft,
    notionLifecycleMap: '{"Done": "completed", "done": "cancelled"}',
  })
  assert.equal(dupKey.ok, false)
})

test('hosted connectors round-trip connector_alias, migrate legacy extra_params, and enforce pinning', () => {
  const route = {
    route_id: 'work',
    sources: ['gmail', 'googlecalendar', 'googletasks', 'linear', 'notion'],
    poll_interval_sec: 600,
    timezone: 'UTC',
    settings: {
      source_configs: {
        gmail: {
          extra_params: { connector_alias: ' work-mail ', includeSpamTrash: true },
        },
        googlecalendar: { connector_alias: 'work-cal' },
        googletasks: { connector_alias: 'work-tasks' },
        linear: { connector_alias: 'work-linear' },
        notion: {
          database_ids: ['260beeb0-57b4-80df-acc9-c3620f730dee'],
          connector_alias: 'work-notion',
        },
      },
    },
  }

  const draft = initialDraft(route)
  assert.equal(draft.gmailConnectorAlias, 'work-mail')
  assert.equal(draft.gmailConnectorAliasPinned, true)
  assert.equal(draft.gmailExtraParams.includes('connector_alias'), false)
  assert.equal(draft.linearConnectorAlias, 'work-linear')
  assert.equal(draft.notionConnectorAlias, 'work-notion')

  const built = buildRouteSettingsPayload(draft, route)
  assert.equal(built.ok, true)
  assert.equal(built.body.source_configs.gmail.connector_alias, 'work-mail')
  assert.deepEqual(built.body.source_configs.gmail.extra_params, { includeSpamTrash: true })
  assert.equal(built.body.source_configs.googlecalendar.connector_alias, 'work-cal')
  assert.equal(built.body.source_configs.googletasks.connector_alias, 'work-tasks')
  assert.equal(built.body.source_configs.linear.connector_alias, 'work-linear')
  assert.equal(built.body.source_configs.notion.connector_alias, 'work-notion')

  const rejectExtraAlias = buildRouteSettingsPayload(
    { ...draft, gmailExtraParams: '{"connector_alias": "other"}' },
    route
  )
  assert.equal(rejectExtraAlias.ok, false)
  assert.match(rejectExtraAlias.error, /dedicated connector_alias field/)

  const rejectRetarget = buildRouteSettingsPayload(
    { ...draft, linearConnectorAlias: 'other-linear' },
    route
  )
  assert.equal(rejectRetarget.ok, false)
  assert.match(rejectRetarget.error, /use a new route/)

  const rejectClear = buildRouteSettingsPayload(
    { ...draft, linearConnectorAlias: '' },
    route
  )
  assert.equal(rejectClear.ok, false)
  assert.match(rejectClear.error, /use a new route/)

  const uncheckedSource = buildRouteSettingsPayload(
    { ...draft, sources: ['gmail', 'googlecalendar', 'googletasks', 'notion'] },
    route,
    ['gmail', 'googlecalendar', 'googletasks', 'notion']
  )
  assert.equal(uncheckedSource.ok, true)
  assert.equal(uncheckedSource.body.source_configs.linear.connector_alias, 'work-linear')

  const unpinnedRoute = {
    route_id: 'fresh',
    sources: ['gmail', 'linear'],
    poll_interval_sec: 600,
    timezone: 'UTC',
    settings: { source_configs: {} },
  }
  const unpinnedDraft = initialDraft(unpinnedRoute)
  assert.equal(unpinnedDraft.gmailConnectorAliasPinned, false)
  const trimmedBuilt = buildRouteSettingsPayload(
    { ...unpinnedDraft, gmailConnectorAlias: '  personal-mail  ', linearConnectorAlias: '   ' },
    unpinnedRoute
  )
  assert.equal(trimmedBuilt.ok, true)
  assert.equal(trimmedBuilt.body.source_configs.gmail.connector_alias, 'personal-mail')
  assert.equal('connector_alias' in trimmedBuilt.body.source_configs.linear, false)
})

test('buildRouteSettingsPayload validates pollInterval, timezone trimming, and availableSources filtering', () => {
  const route = makeRoute({
    sources: [],
    settings: {
      source_configs: {
        connector: { legacy: true },
        phone_reminders: { max_results: 10 },
        stale_source: { foo: 1 },
      },
    },
  })
  const baseDraft = initialDraft(route)

  // pollInterval accepts 0 and positive integers; trims timezone
  const zeroPoll = buildRouteSettingsPayload(
    { ...baseDraft, pollInterval: '0', timezone: '  Asia/Tokyo  ' },
    route,
    []
  )
  assert.equal(zeroPoll.ok, true)
  assert.equal(zeroPoll.body.poll_interval_sec, 0)
  assert.equal(zeroPoll.body.timezone, 'Asia/Tokyo')
  // Empty availableSources preserves existing source_configs keys
  assert.deepEqual(zeroPoll.body.source_configs, {
    connector: { legacy: true },
    phone_reminders: { max_results: 10 },
    stale_source: { foo: 1 },
  })

  const posPoll = buildRouteSettingsPayload({ ...baseDraft, pollInterval: '120' }, route, [
    'connector',
    'phone_reminders',
  ])
  assert.equal(posPoll.ok, true)
  assert.equal(posPoll.body.poll_interval_sec, 120)
  // availableSources excludes 'connector' and drops unlisted keys
  assert.deepEqual(posPoll.body.source_configs, { phone_reminders: { max_results: 10 } })

  for (const badPoll of ['', '   ', '-1', '1.5', 'abc']) {
    assert.deepEqual(
      buildRouteSettingsPayload({ ...baseDraft, pollInterval: badPoll }, route, []),
      { ok: false, error: 'Poll interval must be a non-negative integer.' }
    )
  }

  assert.deepEqual(HOSTED_CONNECTOR_SOURCES, [
    'gmail',
    'googlecalendar',
    'googletasks',
    'linear',
    'notion',
  ])
})

test('buildRouteSettingsPayload short-circuits hosted source validation in canonical order', () => {
  const route = makeRoute({
    sources: ['gmail', 'googlecalendar', 'googletasks', 'linear', 'notion'],
    settings: {
      source_configs: {
        notion: { database_ids: ['260beeb0-57b4-80df-acc9-c3620f730dee'] },
      },
    },
  })
  const validDraft = initialDraft(route)

  // Introduce errors in all 5 hosted sources at once and fix them one by one in canonical order.
  const allBroken = {
    ...validDraft,
    gmailMaxRefetchPerPoll: '0',
    gcalMaxRefetchPerPoll: '0',
    gtMaxRefetchPerPoll: '0',
    linearMaxRefetchPerPoll: '0',
    notionMaxRefetchPerPoll: '0',
  }

  assert.equal(
    buildRouteSettingsPayload(allBroken, route).error,
    'Gmail max_refetch_per_poll must be an integer between 1 and 50.'
  )
  assert.equal(
    buildRouteSettingsPayload({ ...allBroken, gmailMaxRefetchPerPoll: '10' }, route).error,
    'Google Calendar max_refetch_per_poll must be an integer between 1 and 50.'
  )
  assert.equal(
    buildRouteSettingsPayload(
      { ...allBroken, gmailMaxRefetchPerPoll: '10', gcalMaxRefetchPerPoll: '10' },
      route
    ).error,
    'Google Tasks max_refetch_per_poll must be an integer between 1 and 50.'
  )
  assert.equal(
    buildRouteSettingsPayload(
      {
        ...allBroken,
        gmailMaxRefetchPerPoll: '10',
        gcalMaxRefetchPerPoll: '10',
        gtMaxRefetchPerPoll: '10',
      },
      route
    ).error,
    'Linear max_refetch_per_poll must be an integer between 1 and 50.'
  )
  assert.equal(
    buildRouteSettingsPayload(
      {
        ...allBroken,
        gmailMaxRefetchPerPoll: '10',
        gcalMaxRefetchPerPoll: '10',
        gtMaxRefetchPerPoll: '10',
        linearMaxRefetchPerPoll: '10',
      },
      route
    ).error,
    'Notion max_refetch_per_poll must be an integer between 1 and 50.'
  )
})

test('buildRouteSettingsPayload validates triage, instructions, workspaceDir, and action settings bounds', () => {
  const route = makeRoute({ sources: [] })
  const baseDraft = initialDraft(route)

  // Instructions max length
  assert.deepEqual(
    buildRouteSettingsPayload(
      { ...baseDraft, briefInstructions: 'x'.repeat(MAX_INSTRUCTIONS + 1) },
      route,
      []
    ),
    { ok: false, error: `Brief instructions must be at most ${MAX_INSTRUCTIONS} characters.` }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(
      { ...baseDraft, triageInstructions: 'x'.repeat(MAX_INSTRUCTIONS + 1) },
      route,
      []
    ),
    { ok: false, error: `Triage instructions must be at most ${MAX_INSTRUCTIONS} characters.` }
  )

  // Triage rules validation
  assert.deepEqual(
    buildRouteSettingsPayload(
      {
        ...baseDraft,
        triageRules: [{ id: '', title: '   ', enabled: true, sources: [], instruction: 'Do' }],
      },
      route,
      []
    ),
    { ok: false, error: 'Triage Rule 1 requires a non-empty title.' }
  )

  // Workspace dir max length & trimming
  assert.deepEqual(
    buildRouteSettingsPayload(
      { ...baseDraft, workspaceDir: 'w'.repeat(MAX_WORKSPACE_DIR + 1) },
      route,
      []
    ),
    { ok: false, error: `Workspace directory must be at most ${MAX_WORKSPACE_DIR} characters.` }
  )
  const trimmedFields = buildRouteSettingsPayload(
    {
      ...baseDraft,
      workspaceDir: '  /tmp/work  ',
      triageTimeoutSec: String(MIN_TRIAGE_TIMEOUT_SEC),
      triageModel: '  gpt-4o  ',
      triageProvider: '  openai  ',
    },
    route,
    []
  )
  assert.equal(trimmedFields.ok, true)
  assert.equal(trimmedFields.body.workspace_dir, '/tmp/work')
  assert.equal(trimmedFields.body.triage_timeout_sec, MIN_TRIAGE_TIMEOUT_SEC)
  assert.equal(trimmedFields.body.triage_model, 'gpt-4o')
  assert.equal(trimmedFields.body.triage_provider, 'openai')

  // Triage timeout boundaries
  const maxTimeout = buildRouteSettingsPayload(
    { ...baseDraft, triageTimeoutSec: String(MAX_TRIAGE_TIMEOUT_SEC) },
    route,
    []
  )
  assert.equal(maxTimeout.ok, true)
  assert.equal(maxTimeout.body.triage_timeout_sec, MAX_TRIAGE_TIMEOUT_SEC)

  for (const badTimeout of [
    '',
    '   ',
    String(MIN_TRIAGE_TIMEOUT_SEC - 1),
    String(MAX_TRIAGE_TIMEOUT_SEC + 1),
    '30.5',
    'abc',
  ]) {
    assert.deepEqual(
      buildRouteSettingsPayload({ ...baseDraft, triageTimeoutSec: badTimeout }, route, []),
      {
        ok: false,
        error: `Triage timeout must be an integer between ${MIN_TRIAGE_TIMEOUT_SEC} and ${MAX_TRIAGE_TIMEOUT_SEC} seconds.`,
      }
    )
  }

  // Model & provider max lengths
  assert.deepEqual(
    buildRouteSettingsPayload(
      { ...baseDraft, triageModel: 'm'.repeat(MAX_TRIAGE_MODEL + 1) },
      route,
      []
    ),
    { ok: false, error: `Triage model must be at most ${MAX_TRIAGE_MODEL} characters.` }
  )
  assert.deepEqual(
    buildRouteSettingsPayload(
      { ...baseDraft, triageProvider: 'p'.repeat(MAX_TRIAGE_PROVIDER + 1) },
      route,
      []
    ),
    { ok: false, error: `Triage provider must be at most ${MAX_TRIAGE_PROVIDER} characters.` }
  )

  // Triage context detail presets
  for (const preset of ['low', 'medium', 'high']) {
    const okPreset = buildRouteSettingsPayload(
      { ...baseDraft, triageContextDetail: preset },
      route,
      []
    )
    assert.equal(okPreset.ok, true)
    assert.equal(okPreset.body.triage_context_detail, preset)
  }
  assert.deepEqual(
    buildRouteSettingsPayload({ ...baseDraft, triageContextDetail: 'ultra' }, route, []),
    { ok: false, error: 'Triage context detail must be one of: low, medium, high.' }
  )
})
