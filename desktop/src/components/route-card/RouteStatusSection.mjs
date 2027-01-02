import { Badge, Button, Input } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { RUNS_PAGE_SIZE } from '../../constants.mjs'
import {
  decisionVariant,
  formatSourceError,
  formatSummaryWindow,
  formatTimestamp,
} from '../../formatters.mjs'
import { CollapsibleSection } from '../CollapsibleSection.mjs'
import { RunInspectorPanel } from '../RunInspectorPanel.mjs'
import { RouteBackupModal } from './RouteBackupModal.mjs'
import { RouteHealthDrawer, RouteHealthPill } from './RouteHealthDrawer.mjs'

export function RouteHeaderSection({
  ctx,
  route,
  routeId,
  trackedCount,
  activeTimersCount,
  isDirty,
  pendingManualWake,
  routeSourceErrorsCount,
  deliveryWarning,
  waking,
  saving,
  deleting,
  confirmingDelete,
  setConfirmingDelete,
  allExpanded,
  handleWakeNow,
  handleSaveSettings,
  handleToggleAllSections,
  handleDeleteRoute,
  wakeFeedback,
  saveFeedback,
  copiedRebindPrompt,
  handleCopyRebindPrompt,
  stats24h,
  stats7d,
  pendingOutboxCount,
  healthReport,
  healthOpen,
  healthLoading,
  healthError,
  onToggleHealth,
  onRefreshHealth,
  exportingBackup,
  backupOpen,
  onExportBackup,
  onToggleBackup,
  onBackupApplied,
}) {
  return jsxs('header', {
    className: 'hw-card-header',
    children: [
      jsxs('div', {
        className: 'hw-card-header-top',
        children: [
          jsxs('div', {
            className: 'hw-card-title-group',
            children: [
              jsx('h2', { className: 'hw-route-title', children: routeId }),
              jsx(RouteHealthPill, {
                health: healthReport,
                open: healthOpen,
                onToggle: onToggleHealth,
              }),
              jsx(Badge, {
                variant: 'secondary',
                children: `${trackedCount} tracked ${trackedCount === 1 ? 'event' : 'events'}`,
              }),
              activeTimersCount > 0
                ? jsx(Badge, {
                    variant: 'secondary',
                    children: `${activeTimersCount} active ${
                      activeTimersCount === 1 ? 'timer' : 'timers'
                    }`,
                  })
                : null,
              isDirty
                ? jsx(Badge, {
                    variant: 'outline',
                    children: 'Unsaved',
                  })
                : null,
              pendingManualWake
                ? jsx(Badge, { variant: 'default', children: 'Queued for next tick' })
                : null,
              routeSourceErrorsCount > 0
                ? jsx(Badge, {
                    variant: 'destructive',
                    children: `${routeSourceErrorsCount} source ${
                      routeSourceErrorsCount === 1 ? 'error' : 'errors'
                    }`,
                  })
                : null,
              deliveryWarning
                ? jsx(Badge, {
                    variant: deliveryWarning.badgeVariant,
                    children: deliveryWarning.badgeLabel,
                  })
                : null,
            ],
          }),
          jsxs('div', {
            className: 'hw-card-actions',
            children: [
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: 'outline',
                disabled: waking || deleting,
                onClick: () => void handleWakeNow(),
                children: waking ? 'Queuing…' : 'Wake Now',
              }),
              jsx(Button, {
                type: 'button',
                size: 'sm',
                disabled: saving || deleting,
                onClick: () => void handleSaveSettings(),
                children: saving ? 'Saving…' : isDirty ? 'Save Settings *' : 'Save Settings',
              }),
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: 'outline',
                onClick: handleToggleAllSections,
                children: allExpanded ? 'Collapse All' : 'Expand All',
              }),
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: 'outline',
                disabled: exportingBackup || deleting,
                onClick: () => void onExportBackup(),
                children: exportingBackup ? 'Exporting…' : 'Export JSON',
              }),
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: backupOpen ? 'default' : 'outline',
                disabled: deleting,
                onClick: onToggleBackup,
                children: backupOpen ? 'Close Import' : 'Import JSON',
              }),
              confirmingDelete
                ? jsxs('div', {
                    className: 'hw-card-actions',
                    children: [
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'destructive',
                        disabled: deleting,
                        onClick: () => void handleDeleteRoute(),
                        children: deleting ? 'Deleting…' : 'Confirm Delete',
                      }),
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        disabled: deleting,
                        onClick: () => setConfirmingDelete(false),
                        children: 'Cancel',
                      }),
                    ],
                  })
                : jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    disabled: saving || deleting,
                    onClick: () => setConfirmingDelete(true),
                    children: 'Delete Route',
                  }),
            ],
          }),
        ],
      }),
      pendingManualWake || wakeFeedback || saveFeedback
        ? jsxs('div', {
            className: 'hw-status-bar',
            children: [
              pendingManualWake && (!wakeFeedback || wakeFeedback.kind === 'ok')
                ? jsx('span', {
                    role: 'status',
                    className: 'hw-wake-queued',
                    children: 'Manual wake queued for next tick.',
                  })
                : null,
              wakeFeedback && wakeFeedback.kind === 'error'
                ? jsx('span', {
                    role: 'alert',
                    className: 'hw-status-err',
                    children: wakeFeedback.text,
                  })
                : null,
              saveFeedback
                ? jsx('span', {
                    role: saveFeedback.kind === 'error' ? 'alert' : 'status',
                    className:
                      saveFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                    children: saveFeedback.text,
                  })
                : null,
            ],
          })
        : null,
      healthOpen
        ? jsx(RouteHealthDrawer, {
            health: healthReport,
            loading: healthLoading,
            error: healthError,
            onRefresh: onRefreshHealth,
          })
        : null,
      backupOpen
        ? jsx(RouteBackupModal, {
            ctx,
            routeId,
            onApplied: onBackupApplied,
            onClose: onToggleBackup,
          })
        : null,
      deliveryWarning
        ? jsxs('div', {
            role: 'alert',
            className: deliveryWarning.awaitingVerification
              ? 'hw-delivery-banner hw-delivery-banner-verifying'
              : 'hw-delivery-banner',
            children: [
              jsxs('div', {
                className: 'hw-delivery-banner-top',
                children: [
                  jsx('strong', {
                    className: 'hw-delivery-banner-title',
                    children: deliveryWarning.title,
                  }),
                  jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    onClick: () => void handleCopyRebindPrompt(),
                    children: copiedRebindPrompt ? 'Copied Prompt' : 'Copy Re-bind Prompt',
                  }),
                ],
              }),
              jsx('p', {
                className: 'hw-delivery-banner-msg',
                children: deliveryWarning.message,
              }),
              deliveryWarning.metaParts.length > 0
                ? jsx('div', {
                    className: 'hw-delivery-banner-meta',
                    children: deliveryWarning.metaParts.join(' · '),
                  })
                : null,
              jsxs('div', {
                className: 'hw-delivery-banner-hint',
                children: [
                  jsx('span', {
                    children: 'Open a new target chat and send: ',
                  }),
                  jsx('code', {
                    className: 'hw-mono hw-delivery-prompt',
                    children: deliveryWarning.prompt,
                  }),
                ],
              }),
            ],
          })
        : null,
      jsxs('div', {
        className: 'hw-meta-grid',
        children: [
          jsxs('div', {
            className: 'hw-meta-item',
            title: route.session_key || '',
            children: [
              jsx('span', { className: 'hw-meta-label', children: 'Session:' }),
              jsx('code', {
                className: 'hw-mono hw-code-pill',
                children: route.session_key || '—',
              }),
            ],
          }),
          jsxs('div', {
            className: 'hw-meta-item',
            children: [
              jsx('span', { className: 'hw-meta-label', children: 'Seeded:' }),
              jsx('span', { children: formatTimestamp(route.seeded_at) }),
            ],
          }),
          jsxs('div', {
            className: 'hw-meta-item',
            children: [
              jsx('span', { className: 'hw-meta-label', children: 'Last daily brief:' }),
              jsx('span', { children: route.last_daily_brief_date || '—' }),
            ],
          }),
        ],
      }),
      stats24h || stats7d
        ? jsxs('div', {
            className: 'hw-stats-strip',
            children: [
              stats24h
                ? jsxs('div', {
                    className: 'hw-stats-window',
                    children: [
                      jsx('span', { className: 'hw-stats-label', children: '24h:' }),
                      jsx('span', {
                        className:
                          Number(stats24h.errors || 0) > 0 ||
                          Number(stats24h.source_error_runs || 0) > 0
                            ? 'hw-stats-warn'
                            : undefined,
                        children: formatSummaryWindow(stats24h),
                      }),
                    ],
                  })
                : null,
              stats7d
                ? jsxs('div', {
                    className: 'hw-stats-window',
                    children: [
                      jsx('span', { className: 'hw-stats-label', children: '7d:' }),
                      jsx('span', {
                        className:
                          Number(stats7d.errors || 0) > 0 ||
                          Number(stats7d.source_error_runs || 0) > 0
                            ? 'hw-stats-warn'
                            : undefined,
                        children: formatSummaryWindow(stats7d),
                      }),
                    ],
                  })
                : null,
              pendingOutboxCount > 0
                ? jsx(Badge, {
                    variant: 'outline',
                    children: `${pendingOutboxCount} pending outbox`,
                  })
                : null,
            ],
          })
        : null,
    ],
  })
}

export function RouteActivitySection({
  ctx,
  routeId,
  sectionsOpen,
  toggleSection,
  timersSummary,
  activeTimers,
  cancellingTimerId,
  handleCancelTimer,
  handleAddTimer,
  followupTitle,
  setFollowupTitle,
  followupDelay,
  setFollowupDelay,
  addingTimer,
  timerFeedback,
  setTimerFeedback,
  runsSummary,
  runsSummaryTone,
  runsError,
  runsLoading,
  runsOffset,
  runsTotal,
  runsPage,
  fetchRunsPage,
  expandedRunId,
  handleToggleRun,
  runDetails,
  loadingRunId,
  runDetailErrors,
  fetchRunDetail,
  handleChangeRunsPage,
}) {
  return [
    /* 5. Active Follow-Up Timers */
    jsxs(
      CollapsibleSection,
      {
        title: 'Active Follow-Up Timers',
        summary: timersSummary,
        open: sectionsOpen.timers,
        onToggle: () => toggleSection('timers'),
        children: [
          activeTimers.length === 0
            ? jsx('p', { className: 'hw-hint', children: 'No pending follow-up timers.' })
            : jsx('div', {
                className: 'hw-timer-list',
                children: activeTimers.map((timer) => {
                  const itemSource =
                    typeof timer.item_source === 'string' && timer.item_source.trim()
                      ? timer.item_source.trim()
                      : ''
                  const itemId =
                    typeof timer.item_id === 'string' && timer.item_id.trim()
                      ? timer.item_id.trim()
                      : ''
                  const snapshot =
                    timer && timer.item_snapshot && typeof timer.item_snapshot === 'object'
                      ? timer.item_snapshot
                      : null
                  const inboxMeta =
                    snapshot && snapshot.metadata && typeof snapshot.metadata === 'object'
                      ? snapshot.metadata
                      : null
                  const linkedTitle = inboxMeta
                    ? [inboxMeta.title, inboxMeta.subject, inboxMeta.summary, inboxMeta.label].find(
                        (v) => typeof v === 'string' && v.trim()
                      ) || ''
                    : ''
                  const linkedSender = inboxMeta
                    ? [inboxMeta.sender, inboxMeta.organizer].find(
                        (v) => typeof v === 'string' && v.trim()
                      ) || ''
                    : ''
                  return jsxs(
                    'div',
                    {
                      className: 'hw-timer-row',
                      children: [
                        jsxs('div', {
                          className: 'hw-timer-info',
                          children: [
                            jsx('span', { className: 'hw-timer-title', children: timer.title }),
                            jsxs('span', {
                              className: 'hw-timer-meta',
                              children: [
                                `Due: ${formatTimestamp(timer.due_at)} · ID: `,
                                jsx('code', { className: 'hw-mono', children: timer.id }),
                              ],
                            }),
                            itemSource && itemId
                              ? jsxs('span', {
                                  className: 'hw-timer-meta',
                                  children: [
                                    `Item: ${itemSource} · `,
                                    jsx('code', {
                                      className: 'hw-mono',
                                      children: itemId,
                                    }),
                                    snapshot && snapshot.found === false
                                      ? ' · Reference only'
                                      : [linkedTitle, linkedSender ? `(${linkedSender})` : '']
                                          .filter(Boolean)
                                          .join(' ')
                                        ? ` · ${[
                                            linkedTitle,
                                            linkedSender ? `(${linkedSender})` : '',
                                          ]
                                            .filter(Boolean)
                                            .join(' ')}`
                                        : '',
                                  ],
                                })
                              : null,
                          ],
                        }),
                        jsx(Button, {
                          type: 'button',
                          size: 'sm',
                          variant: 'outline',
                          disabled: cancellingTimerId === timer.id,
                          onClick: () => void handleCancelTimer(timer.id),
                          children: cancellingTimerId === timer.id ? 'Cancelling…' : 'Cancel',
                        }),
                      ],
                    },
                    timer.id
                  )
                }),
              }),
          jsxs('form', {
            onSubmit: handleAddTimer,
            className: 'hw-inline-form',
            children: [
              jsxs('label', {
                className: 'hw-field hw-inline-grow',
                children: [
                  jsx('span', { className: 'hw-label', children: 'Add Follow-up' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'Check whether the dentist confirmed Thursday',
                    value: followupTitle,
                    onChange: (e) => {
                      setTimerFeedback(null)
                      setFollowupTitle(e.target.value)
                    },
                    'aria-label': `Follow-up title for ${routeId}`,
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field hw-inline-delay',
                children: [
                  jsx('span', {
                    className: 'hw-label',
                    children: 'Delay (e.g. 1h30m, 45m, 2d)',
                  }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: '1h30m',
                    value: followupDelay,
                    onChange: (e) => {
                      setTimerFeedback(null)
                      setFollowupDelay(e.target.value)
                    },
                    'aria-label': `Follow-up delay for ${routeId}`,
                  }),
                ],
              }),
              jsx(Button, {
                type: 'submit',
                size: 'sm',
                disabled: addingTimer,
                children: addingTimer ? 'Adding…' : 'Add',
              }),
            ],
          }),
          timerFeedback
            ? jsx('span', {
                role: timerFeedback.kind === 'error' ? 'alert' : 'status',
                className: timerFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                children: timerFeedback.text,
              })
            : null,
        ],
      },
      'timers'
    ),

    /* 6. Recent Wake Runs & Source Errors */
    jsxs(
      CollapsibleSection,
      {
        title: 'Recent Wake Runs & Source Errors',
        summary: runsSummary,
        summaryTone: runsSummaryTone,
        open: sectionsOpen.runs,
        onToggle: () => toggleSection('runs'),
        children: [
          runsError
            ? jsxs('div', {
                className: 'hw-status-bar',
                role: 'alert',
                children: [
                  jsx('span', { className: 'hw-status-err', children: runsError }),
                  jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    disabled: runsLoading,
                    onClick: () => void fetchRunsPage(runsOffset),
                    children: 'Retry',
                  }),
                ],
              })
            : null,
          runsTotal === 0 && runsPage.length === 0
            ? jsx('p', { className: 'hw-hint', children: 'No wake runs recorded yet.' })
            : jsx('div', {
                className: 'hw-runs-table-wrap',
                children: jsxs('table', {
                  className: 'hw-runs-table',
                  children: [
                    jsx('thead', {
                      children: jsxs('tr', {
                        children: [
                          jsx('th', { children: 'Trigger' }),
                          jsx('th', { children: 'Decision' }),
                          jsx('th', { children: 'Fetched' }),
                          jsx('th', { children: 'Changed' }),
                          jsx('th', { children: 'Due Timers' }),
                          jsx('th', { children: 'Finished' }),
                          jsx('th', { children: 'Source Errors' }),
                        ],
                      }),
                    }),
                    jsx('tbody', {
                      children: runsPage.flatMap((run) => {
                        const errs = Array.isArray(run.source_errors) ? run.source_errors : []
                        const isExpanded = expandedRunId === run.id
                        const rows = [
                          jsxs(
                            'tr',
                            {
                              className: isExpanded
                                ? 'hw-run-row hw-run-row-selected'
                                : 'hw-run-row',
                              onClick: () => handleToggleRun(run.id),
                              title: 'Click to inspect run trace',
                              children: [
                                jsxs('td', {
                                  children: [
                                    jsx('span', {
                                      className: 'hw-run-chevron',
                                      'aria-hidden': 'true',
                                      children: isExpanded ? '▾' : '▸',
                                    }),
                                    run.trigger || 'poll',
                                  ],
                                }),
                                jsx('td', {
                                  children: jsx(Badge, {
                                    variant: decisionVariant(run.decision),
                                    children: run.decision || 'unknown',
                                  }),
                                }),
                                jsx('td', {
                                  children:
                                    run.fetched_items != null ? String(run.fetched_items) : '—',
                                }),
                                jsx('td', { children: String(run.changed_events ?? 0) }),
                                jsx('td', { children: String(run.due_timers ?? 0) }),
                                jsx('td', { children: formatTimestamp(run.finished_at) }),
                                jsx('td', {
                                  children:
                                    errs.length === 0
                                      ? '—'
                                      : jsx('ul', {
                                          className: 'hw-error-list',
                                          children: errs.map((errItem, idx) =>
                                            jsx(
                                              'li',
                                              { children: formatSourceError(errItem) },
                                              `${run.id}-err-${idx}`
                                            )
                                          ),
                                        }),
                                }),
                              ],
                            },
                            String(run.id)
                          ),
                        ]
                        if (isExpanded) {
                          rows.push(
                            jsx(
                              'tr',
                              {
                                children: jsx('td', {
                                  colSpan: 7,
                                  className: 'hw-run-detail-cell',
                                  children: jsx(RunInspectorPanel, {
                                    detail: runDetails[run.id] || null,
                                    loading: loadingRunId === run.id,
                                    error: runDetailErrors[run.id] || null,
                                    onRetry: () => void fetchRunDetail(run.id),
                                    onExplainItem:
                                      ctx && routeId
                                        ? (source, itemId) =>
                                            ctx.rest(
                                              '/routes/' +
                                                encodeURIComponent(routeId) +
                                                '/items/explain?source=' +
                                                encodeURIComponent(source) +
                                                '&item_id=' +
                                                encodeURIComponent(itemId)
                                            )
                                        : null,
                                  }),
                                }),
                              },
                              `${run.id}-detail`
                            )
                          )
                        }
                        return rows
                      }),
                    }),
                  ],
                }),
              }),
          runsTotal > 0
            ? jsxs('div', {
                className: 'hw-pagination',
                children: [
                  jsx('span', {
                    children:
                      runsPage.length > 0
                        ? `Showing ${runsOffset + 1}–${runsOffset + runsPage.length} of ${runsTotal}${runsLoading ? ' (Loading…)' : ''}`
                        : `Showing 0 of ${runsTotal}${runsLoading ? ' (Loading…)' : ''}`,
                  }),
                  jsxs('div', {
                    className: 'hw-pagination-actions',
                    children: [
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        disabled: runsLoading || runsOffset <= 0,
                        onClick: () => handleChangeRunsPage(runsOffset - RUNS_PAGE_SIZE),
                        children: 'Prev',
                      }),
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        disabled: runsLoading || runsOffset + runsPage.length >= runsTotal,
                        onClick: () => handleChangeRunsPage(runsOffset + RUNS_PAGE_SIZE),
                        children: 'Next',
                      }),
                    ],
                  }),
                ],
              })
            : null,
        ],
      },
      'runs'
    ),
  ]
}
