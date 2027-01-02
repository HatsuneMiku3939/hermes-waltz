import { Badge, Button } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { decisionVariant, formatTimestamp, itemStatusVariant } from '../formatters.mjs'

export function stripUntrustedExcerpt(value) {
  if (typeof value !== 'string') {
    return ''
  }
  return value
    .replace(/^<untrusted_external_excerpt>/, '')
    .replace(/<\/untrusted_external_excerpt>$/, '')
    .trim()
}

function renderIngestBody(event) {
  const itemStatus = stripUntrustedExcerpt(event.item_status)
  const isCollapsed = Boolean(event.collapsed && event.count > 1)
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      isCollapsed
        ? jsx(Badge, {
            variant: 'outline',
            children: `unchanged × ${event.count} polls`,
          })
        : jsx(Badge, {
            variant: itemStatusVariant(event.status),
            children: event.status || 'unknown',
          }),
      !isCollapsed
        ? event.snapshot_changed
          ? jsx(Badge, { variant: 'default', children: 'snapshot changed' })
          : jsx(Badge, { variant: 'outline', children: 'unchanged hash' })
        : null,
      itemStatus
        ? jsx(Badge, { variant: 'secondary', children: `status: ${itemStatus}` })
        : null,
      event.snapshot_hash
        ? jsx('code', { className: 'hw-mono', children: String(event.snapshot_hash) })
        : null,
    ],
  })
}

function renderTriageBody(event) {
  const rules = Array.isArray(event.matched_triage_rules) ? event.matched_triage_rules : null
  const remindList = Array.isArray(event.remind_before) ? event.remind_before : []
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      event.ran
        ? jsx(Badge, {
            variant: event.notify ? 'default' : 'secondary',
            children: event.notify ? 'notify' : event.notify === false ? 'silent' : 'error',
          })
        : jsx(Badge, {
            variant: 'outline',
            children: `skipped: ${event.skipped_reason || 'skipped'}`,
          }),
      event.mode ? jsx(Badge, { variant: 'outline', children: String(event.mode) }) : null,
      event.urgency ? jsx(Badge, { variant: 'secondary', children: String(event.urgency) }) : null,
      event.selected ? jsx(Badge, { variant: 'default', children: 'selected' }) : null,
      event.ran && rules === null
        ? jsx('span', { className: 'hw-hint', children: 'rules: not recorded' })
        : rules && rules.length > 0
          ? jsxs('span', {
              className: 'hw-hint',
              children: `rules: ${rules.map((r) => r.title || r.id).join(', ')}`,
            })
          : null,
      remindList.length > 0
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `remind_before: ${remindList.join(', ')}`,
          })
        : null,
      event.reason
        ? jsx('span', { className: 'hw-explain-reason', children: String(event.reason) })
        : null,
    ],
  })
}

function renderReminderBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, {
        variant: 'default',
        children: event.remind_before_triggered
          ? `remind_before (${event.remind_before_triggered})`
          : 'remind_due',
      }),
      typeof event.minutes_until_start === 'number'
        ? jsx('span', {
            className: 'hw-hint',
            children: `${event.minutes_until_start}m until start`,
          })
        : null,
    ],
  })
}

function renderDeliveryBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, {
        variant: decisionVariant(event.decision),
        children: event.decision || 'delivery',
      }),
      event.is_retry ? jsx(Badge, { variant: 'outline', children: 'outbox_retry' }) : null,
      event.outbox_id != null
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `outbox #${event.outbox_id}`,
          })
        : null,
      event.outbox_status
        ? jsx(Badge, { variant: 'outline', children: String(event.outbox_status) })
        : null,
      typeof event.attempts === 'number'
        ? jsx('span', { className: 'hw-hint', children: `attempts=${event.attempts}` })
        : null,
      event.last_error
        ? jsx('span', { className: 'hw-status-err', children: String(event.last_error) })
        : null,
    ],
  })
}

function renderTimerBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, { variant: 'secondary', children: event.status || 'timer' }),
      jsx('span', { children: stripUntrustedExcerpt(event.title) || event.timer_id }),
      event.due_at
        ? jsx('span', { className: 'hw-hint', children: `Due: ${formatTimestamp(event.due_at)}` })
        : null,
    ],
  })
}

const EVENT_BODY_RENDERERS = {
  ingest: renderIngestBody,
  triage: renderTriageBody,
  reminder: renderReminderBody,
  delivery: renderDeliveryBody,
  timer: renderTimerBody,
}

function renderEventBody(event) {
  if (!event || typeof event !== 'object') {
    return null
  }
  const renderer = EVENT_BODY_RENDERERS[event.type]
  return renderer ? renderer(event) : null
}

function renderExplainState(itemState) {
  if (!itemState) {
    return null
  }
  const itemStatus = stripUntrustedExcerpt(itemState.status)
  return jsxs('div', {
    className: 'hw-explain-state',
    children: [
      jsx('span', {
        children: `Rev ${itemState.revision} (processed ${itemState.processed_revision}, notified ${itemState.notified_revision})`,
      }),
      jsx('span', {
        children: `First seen: ${formatTimestamp(itemState.first_seen_at)}`,
      }),
      jsx('span', {
        children: `Last seen: ${formatTimestamp(itemState.last_seen_at)}`,
      }),
      itemStatus ? jsx(Badge, { variant: 'outline', children: itemStatus }) : null,
      itemState.in_latest_poll === false
        ? jsx(Badge, { variant: 'outline', children: 'not in latest poll' })
        : null,
      Array.isArray(itemState.remind_before) && itemState.remind_before.length > 0
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `remind: ${itemState.remind_before.join(', ')}`,
          })
        : null,
    ],
  })
}

function renderTimelineEvents(timeline, runsScanned) {
  if (timeline.length === 0) {
    return jsx('span', {
      className: 'hw-hint',
      children: `No matching run events found across ${runsScanned || 0} scanned runs.`,
    })
  }
  return jsx('div', {
    className: 'hw-explain-timeline',
    children: timeline.map((ev, idx) => {
      const isCollapsed = Boolean(ev.collapsed && ev.count > 1)
      const runLabel =
        isCollapsed && ev.first_run_id != null && ev.last_run_id != null
          ? `run #${ev.first_run_id} → #${ev.last_run_id}`
          : ev.run_id != null
            ? `run #${ev.run_id}`
            : null
      const timeLabel =
        isCollapsed && ev.first_timestamp && ev.last_timestamp
          ? `${formatTimestamp(ev.first_timestamp)} – ${formatTimestamp(ev.last_timestamp)}`
          : ev.timestamp
            ? formatTimestamp(ev.timestamp)
            : null
      return jsxs(
        'div',
        {
          className: 'hw-explain-event',
          children: [
            jsxs('div', {
              className: 'hw-explain-event-head',
              children: [
                jsx(Badge, {
                  variant: 'outline',
                  children: ev.type || 'event',
                }),
                runLabel
                  ? jsx('code', {
                      className: 'hw-mono',
                      children: runLabel,
                    })
                  : null,
                ev.trigger
                  ? jsx('span', {
                      className: 'hw-hint',
                      children: String(ev.trigger),
                    })
                  : null,
                timeLabel
                  ? jsx('span', {
                      className: 'hw-hint',
                      children: timeLabel,
                    })
                  : null,
              ],
            }),
            renderEventBody(ev),
          ],
        },
        `ev-${ev.type || 'e'}-${ev.run_id || ev.timer_id || idx}-${idx}`
      )
    }),
  })
}

function renderExplainContent({ data, loading, error, onRetry, itemState, timeline }) {
  if (loading) {
    return jsx('span', { className: 'hw-hint', children: 'Loading item timeline…' })
  }
  if (error) {
    return jsxs('div', {
      className: 'hw-status-bar',
      children: [
        jsx('span', { className: 'hw-status-err', role: 'alert', children: error }),
        onRetry
          ? jsx(Button, {
              type: 'button',
              size: 'sm',
              variant: 'outline',
              onClick: onRetry,
              children: 'Retry',
            })
          : null,
      ],
    })
  }
  if (!data || data.found === false) {
    return jsx('span', {
      className: 'hw-hint',
      children: 'No durable state found for this item in inbox_events.',
    })
  }
  return jsxs('div', {
    className: 'hw-explain-body',
    children: [
      renderExplainState(itemState),
      renderTimelineEvents(timeline, data.runs_scanned),
      data.truncated
        ? jsx('span', {
            className: 'hw-hint',
            children: `Scanned latest ${data.runs_scanned} runs (older history truncated).`,
          })
        : null,
    ],
  })
}

export function ItemExplainDrawer({
  source,
  itemId,
  title,
  data,
  loading,
  error,
  onClose,
  onRetry,
}) {
  const itemState = data && data.item && typeof data.item === 'object' ? data.item : null
  const timeline = data && Array.isArray(data.timeline) ? data.timeline : []
  const displayTitle =
    (itemState && stripUntrustedExcerpt(itemState.title)) || title || itemId || '(untitled)'

  return jsxs('div', {
    className: 'hw-explain-drawer',
    role: 'region',
    'aria-label': `Why timeline for ${itemId}`,
    children: [
      jsxs('div', {
        className: 'hw-explain-head',
        children: [
          jsxs('div', {
            className: 'hw-explain-title-group',
            children: [
              jsx('h5', { className: 'hw-inspector-title', children: 'Why Timeline' }),
              jsx(Badge, { variant: 'outline', children: source }),
              jsx('code', { className: 'hw-mono hw-code-pill', children: itemId }),
              jsx('span', { className: 'hw-inspector-item-title', children: displayTitle }),
            ],
          }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            onClick: onClose,
            children: 'Close',
          }),
        ],
      }),
      renderExplainContent({ data, loading, error, onRetry, itemState, timeline }),
    ],
  })
}
