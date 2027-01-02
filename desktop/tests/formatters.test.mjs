import assert from 'node:assert/strict'
import test from 'node:test'
import {
  buildRebindPrompt,
  decisionVariant,
  errorMessage,
  formatJsonObject,
  formatPollInterval,
  formatSourceError,
  formatSummaryWindow,
  formatTimeUntil,
  formatTimestamp,
  healthCheckVariant,
  itemStatusVariant,
  normalizeSourceList,
  normalizeSourceName,
  parseJsonObject,
  readSourceConfig,
  summarizeDeliveryHealth,
  summarizeRouteHealth,
} from '../src/formatters.mjs'

test('normalizeSourceName and normalizeSourceList handle strings and objects', () => {
  assert.equal(normalizeSourceName('  Gmail '), 'gmail')
  assert.equal(normalizeSourceName({ type: 'GoogleCalendar' }), 'googlecalendar')
  assert.equal(normalizeSourceName({ name: 'phone_calls' }), '')
  assert.equal(normalizeSourceName(null), '')

  assert.deepEqual(normalizeSourceList(['Gmail', 'gmail', { type: 'googlecalendar' }, '']), [
    'gmail',
    'googlecalendar',
  ])
})

test('formatPollInterval formats seconds, minutes, hours, and invalid inputs', () => {
  assert.equal(formatPollInterval(45), '45s')
  assert.equal(formatPollInterval(600), '10m')
  assert.equal(formatPollInterval(3600), '1h')
  assert.equal(formatPollInterval(5400), '90m')
  assert.equal(formatPollInterval(0), '0s')
  assert.equal(formatPollInterval(''), 'custom')
})

test('formatJsonObject and parseJsonObject validate JSON objects strictly', () => {
  assert.equal(formatJsonObject({ b: 2, a: 1 }), '{\n  "b": 2,\n  "a": 1\n}')
  assert.equal(formatJsonObject(null), '{}')

  assert.deepEqual(parseJsonObject('', 'extra_params'), { ok: true, value: {} })
  assert.deepEqual(parseJsonObject('{"k": 1}', 'extra_params'), { ok: true, value: { k: 1 } })
  const arrRes = parseJsonObject('[1, 2]', 'extra_params')
  assert.equal(arrRes.ok, false)
  assert.match(arrRes.error, /JSON object/)
  const badRes = parseJsonObject('{bad', 'extra_params')
  assert.equal(badRes.ok, false)
  assert.match(badRes.error, /invalid JSON/)
})

test('badge variants and helper formatters return expected shapes', () => {
  assert.equal(decisionVariant('DELIVERED'), 'default')
  assert.equal(decisionVariant('OUTBOX_EXPIRED'), 'destructive')
  assert.equal(decisionVariant('TRIAGE_ERROR'), 'destructive')
  assert.equal(decisionVariant('SILENT'), 'secondary')

  assert.equal(itemStatusVariant('changed'), 'default')
  assert.equal(itemStatusVariant('historical_absorbed'), 'outline')
  assert.equal(itemStatusVariant('unchanged'), 'secondary')

  assert.equal(errorMessage(new Error('boom'), 'fallback'), 'boom')
  assert.equal(errorMessage({}, 'fallback'), 'fallback')
  assert.equal(formatSourceError({ source: 'gmail', error: 'timeout' }), 'gmail: timeout')
  assert.deepEqual(readSourceConfig({ source_configs: { gmail: { max_results: 10 } } }, 'gmail'), {
    max_results: 10,
  })
  assert.equal(
    formatSummaryWindow({
      total_runs: 3,
      delivered: 1,
      silent: 2,
      errors: 0,
      source_error_runs: 1,
    }),
    '3 runs · 1 delivered · 2 silent · 0 errors · 1 source err',
  )
})

test('formatTimestamp and formatTimeUntil handle missing, past, and future timestamps', () => {
  assert.equal(formatTimestamp(''), '—')
  assert.equal(formatTimestamp('not-a-date'), 'not-a-date')
  assert.ok(formatTimestamp('2026-12-19T12:00:00Z').length > 0)

  assert.equal(formatTimeUntil(''), null)
  assert.equal(formatTimeUntil('not-a-date'), null)
  assert.equal(formatTimeUntil(new Date(Date.now() - 60_000).toISOString()), null)
  assert.equal(formatTimeUntil(new Date(Date.now() + 20_000).toISOString()), '<1m')
  assert.match(formatTimeUntil(new Date(Date.now() + 3_700_000).toISOString()), /^1h/)
})

test('buildRebindPrompt and summarizeDeliveryHealth cover healthy, unreachable, and verifying states', () => {
  assert.equal(
    buildRebindPrompt('work'),
    'Re-bind my Waltz route "work" to this chat using waltz_bind with must_exist=true.',
  )
  assert.equal(summarizeDeliveryHealth(null, 'personal'), null)
  assert.equal(summarizeDeliveryHealth({ status: 'healthy', warning: false }, 'personal'), null)
  assert.equal(summarizeDeliveryHealth({ status: 'degraded', warning: false }, 'personal'), null)

  const unreachable = summarizeDeliveryHealth(
    {
      status: 'unreachable',
      warning: true,
      awaiting_verification: false,
      consecutive_failures: 3,
      expired_outbox_count: 1,
      last_error_at: '2026-12-20T09:55:00Z',
      last_error: 'Delivery adapter returned False',
      warning_message: 'Channel unreachable.',
    },
    'personal',
  )
  assert.ok(unreachable)
  assert.equal(unreachable.badgeLabel, 'Channel Unreachable')
  assert.equal(unreachable.badgeVariant, 'destructive')
  assert.equal(unreachable.awaitingVerification, false)
  assert.equal(unreachable.message, 'Channel unreachable.')
  assert.ok(unreachable.metaParts.some((part) => part.includes('3 consecutive failures')))
  assert.ok(unreachable.metaParts.some((part) => part.includes('1 expired delivery')))
  assert.ok(unreachable.prompt.includes('route "personal"'))

  const verifying = summarizeDeliveryHealth(
    {
      status: 'unreachable',
      warning: true,
      awaiting_verification: true,
      consecutive_failures: 3,
      expired_outbox_count: 0,
      last_error: 'old error',
    },
    'work',
  )
  assert.ok(verifying)
  assert.equal(verifying.badgeLabel, 'Re-bound · Verifying')
  assert.equal(verifying.badgeVariant, 'outline')
  assert.equal(verifying.awaitingVerification, true)
  assert.match(verifying.title, /waiting for delivery verification/)
})

test('summarizeRouteHealth and healthCheckVariant cover healthy, degraded, and unhealthy states', () => {
  assert.equal(summarizeRouteHealth(null), null)

  const healthy = summarizeRouteHealth({
    status: 'healthy',
    summary: 'All 6 checks passing',
    checks: [{ code: 'SCHEDULER_STALLED', status: 'ok', message: 'ok', details: {} }],
  })
  assert.equal(healthy.pillLabel, 'Healthy')
  assert.equal(healthy.toneClass, 'hw-health-pill-healthy')
  assert.equal(healthy.failingCount, 0)

  const degraded = summarizeRouteHealth({
    status: 'degraded',
    summary: '1 warning: OUTBOX_BACKLOG',
    checks: [
      { code: 'OUTBOX_BACKLOG', status: 'warning', message: '3 pending', details: {} },
      { code: 'SCHEDULER_STALLED', status: 'ok', message: 'ok', details: {} },
    ],
  })
  assert.equal(degraded.pillLabel, 'Degraded (1)')
  assert.equal(degraded.toneClass, 'hw-health-pill-degraded')

  const unhealthy = summarizeRouteHealth({
    status: 'unhealthy',
    summary: '1 error, 1 warning',
    checks: [
      { code: 'WORKSPACE_DIR_MISSING', status: 'error', message: 'missing', details: {} },
      { code: 'OUTBOX_BACKLOG', status: 'warning', message: '3 pending', details: {} },
    ],
  })
  assert.equal(unhealthy.pillLabel, 'Unhealthy (2)')
  assert.equal(unhealthy.toneClass, 'hw-health-pill-unhealthy')

  assert.equal(healthCheckVariant('error'), 'destructive')
  assert.equal(healthCheckVariant('warning'), 'outline')
  assert.equal(healthCheckVariant('ok'), 'secondary')
})
