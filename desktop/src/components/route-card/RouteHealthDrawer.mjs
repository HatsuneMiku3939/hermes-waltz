import { Badge, Button } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { formatTimestamp, healthCheckVariant, summarizeRouteHealth } from '../../formatters.mjs'

function formatHealthCheckDetails(details) {
  if (!details || typeof details !== 'object') {
    return ''
  }
  const parts = []
  if (details.paused === true) {
    parts.push('paused')
  }
  if (typeof details.mode === 'string' && details.mode) {
    parts.push(`mode=${details.mode}`)
  }
  if (typeof details.age_sec === 'number' && typeof details.threshold_sec === 'number') {
    parts.push(`age=${Math.round(details.age_sec)}s / ${details.threshold_sec}s`)
  }
  if (typeof details.pending_count === 'number' && details.pending_count > 0) {
    parts.push(`pending=${details.pending_count}`)
  }
  if (typeof details.consecutive_triage_errors === 'number' && details.consecutive_triage_errors > 0) {
    parts.push(`streak=${details.consecutive_triage_errors}`)
  }
  if (Array.isArray(details.failing_sources) && details.failing_sources.length > 0) {
    parts.push(`failing=${details.failing_sources.join(', ')}`)
  }
  if (typeof details.workspace_dir === 'string' && details.workspace_dir) {
    parts.push(`dir=${details.workspace_dir}`)
  }
  return parts.join(' · ')
}

export function RouteHealthPill({ health, open, onToggle }) {
  const info = summarizeRouteHealth(health)
  if (!info) {
    return null
  }
  return jsxs('button', {
    type: 'button',
    className: `hw-health-pill ${info.toneClass}`,
    'aria-expanded': open,
    title: info.summary || 'Toggle deterministic route health diagnostics',
    onClick: onToggle,
    children: [
      jsx('span', { className: 'hw-health-dot', 'aria-hidden': 'true' }),
      jsx('span', { children: info.pillLabel }),
      jsx('span', {
        className: 'hw-health-chevron',
        'aria-hidden': 'true',
        children: open ? '▾' : '▸',
      }),
    ],
  })
}

export function RouteHealthDrawer({ health, loading, error, onRefresh }) {
  const info = summarizeRouteHealth(health)
  if (!info) {
    return null
  }
  return jsxs('div', {
    className: 'hw-health-drawer',
    role: 'region',
    'aria-label': 'Route health diagnostics',
    children: [
      jsxs('div', {
        className: 'hw-health-drawer-head',
        children: [
          jsxs('div', {
            className: 'hw-health-drawer-summary',
            children: [
              jsx('strong', { children: 'Health Diagnostics' }),
              info.summary ? jsx('span', { className: 'hw-hint', children: info.summary }) : null,
              info.checkedAt
                ? jsx('span', {
                    className: 'hw-hint',
                    children: `Checked ${formatTimestamp(info.checkedAt)}`,
                  })
                : null,
            ],
          }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            disabled: loading,
            onClick: () => void onRefresh(),
            children: loading ? 'Refreshing…' : 'Refresh',
          }),
        ],
      }),
      error
        ? jsx('div', {
            role: 'alert',
            className: 'hw-status-err',
            children: error,
          })
        : null,
      jsx('div', {
        className: 'hw-health-check-list',
        children: info.checks.map((check) => {
          const detailsText = formatHealthCheckDetails(check.details)
          return jsxs(
            'div',
            {
              className: 'hw-health-check-row',
              children: [
                jsxs('div', {
                  className: 'hw-health-check-main',
                  children: [
                    jsx(Badge, {
                      variant: healthCheckVariant(check.status),
                      children: String(check.status || 'ok').toUpperCase(),
                    }),
                    jsx('code', { className: 'hw-mono hw-health-check-code', children: check.code }),
                    jsx('span', { className: 'hw-health-check-msg', children: check.message }),
                  ],
                }),
                detailsText
                  ? jsx('span', { className: 'hw-mono hw-hint', children: detailsText })
                  : null,
              ],
            },
            check.code
          )
        }),
      }),
    ],
  })
}
