export function errorMessage(err, fallback) {
  if (!err) {
    return fallback
  }
  if (typeof err === 'string') {
    return err
  }
  if (typeof err.message === 'string' && err.message.trim()) {
    return err.message
  }
  if (typeof err.detail === 'string' && err.detail.trim()) {
    return err.detail
  }
  return fallback
}

export function normalizeSourceName(entry) {
  if (typeof entry === 'string') {
    return entry.trim().toLowerCase()
  }
  if (entry && typeof entry === 'object' && typeof entry.type === 'string') {
    return entry.type.trim().toLowerCase()
  }
  return ''
}

export function normalizeSourceList(entries) {
  const seen = new Set()
  const out = []
  for (const entry of entries || []) {
    const name = normalizeSourceName(entry)
    if (name && !seen.has(name)) {
      seen.add(name)
      out.push(name)
    }
  }
  return out
}

export function formatTimestamp(isoString) {
  if (!isoString) {
    return '—'
  }
  const parsed = new Date(isoString)
  if (Number.isNaN(parsed.getTime())) {
    return String(isoString)
  }
  return parsed.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatPollInterval(rawValue) {
  const sec = Number(rawValue)
  if (!Number.isFinite(sec) || sec < 0 || String(rawValue ?? '').trim() === '') {
    return 'custom'
  }
  if (sec === 0) {
    return '0s'
  }
  if (sec % 3600 === 0) {
    return `${sec / 3600}h`
  }
  if (sec % 60 === 0) {
    return `${sec / 60}m`
  }
  return `${sec}s`
}

export function formatTimeUntil(isoString) {
  if (!isoString) {
    return null
  }
  const dueMs = new Date(isoString).getTime()
  if (!Number.isFinite(dueMs)) {
    return null
  }
  const diffSec = Math.round((dueMs - Date.now()) / 1000)
  if (diffSec <= 0) {
    return null
  }
  if (diffSec < 60) {
    return '<1m'
  }
  const mins = Math.floor(diffSec / 60)
  if (mins < 60) {
    return `${mins}m`
  }
  const hours = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hours < 24) {
    return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`
  }
  const days = Math.floor(hours / 24)
  const remHours = hours % 24
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`
}

export function formatSourceError(errItem) {
  if (typeof errItem === 'string') {
    return errItem
  }
  if (errItem && typeof errItem === 'object') {
    const src = errItem.source ? String(errItem.source) : 'source'
    const msg = errItem.error ? String(errItem.error) : JSON.stringify(errItem)
    return `${src}: ${msg}`
  }
  return String(errItem)
}

export function decisionVariant(decision) {
  const value = String(decision || '').toUpperCase()
  if (value === 'DELIVERED' || value === 'NOTIFIED') {
    return 'default'
  }
  if (
    value === 'DELIVERY_FAILED' ||
    value === 'OUTBOX_EXPIRED' ||
    value === 'TRIAGE_ERROR' ||
    value === 'ERROR' ||
    value === 'FAILED'
  ) {
    return 'destructive'
  }
  return 'secondary'
}

export function itemStatusVariant(status) {
  const value = String(status || '').toLowerCase()
  if (value === 'changed' || value === 'remind_due') {
    return 'default'
  }
  if (value === 'historical_absorbed') {
    return 'outline'
  }
  return 'secondary'
}

export function readSourceConfig(settings, name) {
  const configs = settings && typeof settings.source_configs === 'object' && settings.source_configs
    ? settings.source_configs
    : {}
  const cfg = configs[name]
  return cfg && typeof cfg === 'object' ? cfg : {}
}

export function formatJsonObject(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return '{}'
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return '{}'
  }
}

export function parseJsonObject(rawText, fieldLabel) {
  const trimmed = typeof rawText === 'string' ? rawText.trim() : ''
  if (!trimmed) {
    return { ok: true, value: {} }
  }
  try {
    const parsed = JSON.parse(trimmed)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return {
        ok: false,
        error: `${fieldLabel} must be a JSON object (for example {}).`,
      }
    }
    return { ok: true, value: parsed }
  } catch (err) {
    return {
      ok: false,
      error: `${fieldLabel} has invalid JSON: ${errorMessage(err, 'syntax error')}`,
    }
  }
}

export function formatSummaryWindow(stats) {
  const total = Number(stats.total_runs || 0)
  const delivered = Number(stats.delivered || 0)
  const silent = Number(stats.silent || 0)
  const errors = Number(stats.errors || 0)
  const sourceErrors = Number(stats.source_error_runs || 0)
  const parts = [
    `${total} ${total === 1 ? 'run' : 'runs'}`,
    `${delivered} delivered`,
    `${silent} silent`,
    `${errors} ${errors === 1 ? 'error' : 'errors'}`,
  ]
  if (sourceErrors > 0) {
    parts.push(`${sourceErrors} source ${sourceErrors === 1 ? 'err' : 'errs'}`)
  }
  return parts.join(' · ')
}

export function extractHostedConnectorAlias(cfg) {
  if (!cfg || typeof cfg !== 'object') {
    return ''
  }
  if (typeof cfg.connector_alias === 'string' && cfg.connector_alias.trim()) {
    return cfg.connector_alias.trim()
  }
  const extra = cfg.extra_params
  if (extra && typeof extra === 'object' && !Array.isArray(extra)) {
    if (typeof extra.connector_alias === 'string' && extra.connector_alias.trim()) {
      return extra.connector_alias.trim()
    }
  }
  return ''
}

export function formatExtraParamsWithoutConnectorAlias(rawExtra) {
  if (!rawExtra || typeof rawExtra !== 'object' || Array.isArray(rawExtra)) {
    return formatJsonObject(rawExtra)
  }
  const cleaned = { ...rawExtra }
  delete cleaned.connector_alias
  return formatJsonObject(cleaned)
}

export function buildRebindPrompt(routeId) {
  const safeId = String(routeId || '').trim() || 'personal'
  return `Re-bind my Waltz route "${safeId}" to this chat using waltz_bind with must_exist=true.`
}

export function summarizeDeliveryHealth(deliveryHealth, routeId) {
  if (!deliveryHealth || typeof deliveryHealth !== 'object' || !deliveryHealth.warning) {
    return null
  }
  const awaitingVerification = Boolean(deliveryHealth.awaiting_verification)
  const failures = Number(deliveryHealth.consecutive_failures || 0)
  const expired = Number(deliveryHealth.expired_outbox_count || 0)
  const metaParts = []
  if (failures > 0) {
    metaParts.push(`${failures} consecutive ${failures === 1 ? 'failure' : 'failures'}`)
  }
  if (expired > 0) {
    metaParts.push(`${expired} expired ${expired === 1 ? 'delivery' : 'deliveries'}`)
  }
  if (deliveryHealth.last_error_at) {
    metaParts.push(`last error ${formatTimestamp(deliveryHealth.last_error_at)}`)
  }
  if (deliveryHealth.last_error) {
    metaParts.push(String(deliveryHealth.last_error))
  }
  const safeId = String(routeId || '').trim() || 'personal'
  const fallbackMessage = awaitingVerification
    ? `Route '${safeId}' was re-bound to a new channel and is waiting for its first successful delivery to clear this warning.`
    : `Deliveries to the bound channel for route '${safeId}' have repeatedly failed or expired. The channel may have been deleted, archived, or become unreachable.`
  return {
    awaitingVerification,
    badgeLabel: awaitingVerification ? 'Re-bound · Verifying' : 'Channel Unreachable',
    badgeVariant: awaitingVerification ? 'outline' : 'destructive',
    title: awaitingVerification
      ? 'Route re-bound - waiting for delivery verification'
      : 'Bound channel appears unreachable',
    message: deliveryHealth.warning_message || fallbackMessage,
    metaParts,
    prompt: buildRebindPrompt(safeId),
  }
}

export function summarizeRouteHealth(health) {
  if (!health || typeof health !== 'object') {
    return null
  }
  const checks = Array.isArray(health.checks) ? health.checks : []
  const errorCount = checks.filter((item) => item && item.status === 'error').length
  const warningCount = checks.filter((item) => item && item.status === 'warning').length
  const failingCount = errorCount + warningCount
  const rawStatus = typeof health.status === 'string' ? health.status.toLowerCase() : ''
  const status =
    rawStatus === 'unhealthy' || rawStatus === 'degraded' || rawStatus === 'healthy'
      ? rawStatus
      : errorCount > 0
        ? 'unhealthy'
        : warningCount > 0
          ? 'degraded'
          : 'healthy'

  let pillLabel = 'Healthy'
  let toneClass = 'hw-health-pill-healthy'
  if (status === 'unhealthy') {
    pillLabel = `Unhealthy (${failingCount || 1})`
    toneClass = 'hw-health-pill-unhealthy'
  } else if (status === 'degraded') {
    pillLabel = `Degraded (${failingCount || 1})`
    toneClass = 'hw-health-pill-degraded'
  }

  return {
    status,
    summary: typeof health.summary === 'string' ? health.summary : '',
    checkedAt: health.checked_at || null,
    checks,
    errorCount,
    warningCount,
    failingCount,
    pillLabel,
    toneClass,
  }
}

export function healthCheckVariant(status) {
  const value = String(status || '').toLowerCase()
  if (value === 'error') {
    return 'destructive'
  }
  if (value === 'warning') {
    return 'outline'
  }
  return 'secondary'
}

export function formatTimersSummary(activeTimers) {
  if (!Array.isArray(activeTimers) || activeTimers.length === 0) {
    return '0 active'
  }
  let soonestDueAt = null
  let soonestMs = Infinity
  for (const timer of activeTimers) {
    if (!timer || !timer.due_at) {
      continue
    }
    const ms = new Date(timer.due_at).getTime()
    if (Number.isFinite(ms) && ms < soonestMs) {
      soonestMs = ms
      soonestDueAt = timer.due_at
    }
  }
  if (!soonestDueAt) {
    return `${activeTimers.length} active`
  }
  const until = formatTimeUntil(soonestDueAt)
  return until
    ? `${activeTimers.length} active · next in ${until}`
    : `${activeTimers.length} active · next due now`
}
