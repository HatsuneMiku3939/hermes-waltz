import { Badge, Button } from '@hermes/plugin-sdk'
import { useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import {
  decisionVariant,
  errorMessage,
  formatSourceError,
  formatTimestamp,
  itemStatusVariant,
} from '../formatters.mjs'
import { ItemExplainDrawer } from './ItemExplainDrawer.mjs'

export function RunInspectorPanel({ detail, loading, error, onRetry, onExplainItem }) {
  const [showPayload, setShowPayload] = useState(false)
  const [selectedItem, setSelectedItem] = useState(null)
  const [explainData, setExplainData] = useState(null)
  const [explainLoading, setExplainLoading] = useState(false)
  const [explainError, setExplainError] = useState(null)
  const explainSeqRef = useRef(0)

  const clearItemExplain = () => {
    explainSeqRef.current += 1
    setSelectedItem(null)
    setExplainData(null)
    setExplainError(null)
    setExplainLoading(false)
  }

  const loadItemExplain = async (source, itemId, title) => {
    if (!onExplainItem || !source || !itemId) {
      return
    }
    const seq = ++explainSeqRef.current
    setSelectedItem({ source, itemId, title })
    setExplainData(null)
    setExplainLoading(true)
    setExplainError(null)
    try {
      const data = await onExplainItem(source, itemId)
      if (explainSeqRef.current !== seq) {
        return
      }
      setExplainData(data)
    } catch (err) {
      if (explainSeqRef.current !== seq) {
        return
      }
      setExplainData(null)
      setExplainError(errorMessage(err, 'Failed to load item timeline.'))
    } finally {
      if (explainSeqRef.current === seq) {
        setExplainLoading(false)
      }
    }
  }

  const handleItemClick = (item) => {
    if (!onExplainItem || !item || !item.source || !item.item_id) {
      return
    }
    if (
      selectedItem &&
      selectedItem.source === item.source &&
      selectedItem.itemId === item.item_id
    ) {
      clearItemExplain()
      return
    }
    void loadItemExplain(item.source, item.item_id, item.title || item.item_id)
  }

  if (loading) {
    return jsx('div', {
      className: 'hw-inspector',
      children: jsx('span', { className: 'hw-hint', children: 'Loading run trace…' }),
    })
  }

  if (error) {
    return jsxs('div', {
      className: 'hw-inspector',
      children: [
        jsxs('div', {
          className: 'hw-status-bar',
          children: [
            jsx('span', { className: 'hw-status-err', role: 'alert', children: error }),
            jsx(Button, {
              type: 'button',
              size: 'sm',
              variant: 'outline',
              onClick: onRetry,
              children: 'Retry',
            }),
          ],
        }),
      ],
    })
  }

  const trace = detail && detail.trace && typeof detail.trace === 'object' ? detail.trace : null
  const hasTrace = Boolean(trace && Object.keys(trace).length > 0)
  const sourceErrors = detail && Array.isArray(detail.source_errors) ? detail.source_errors : []

  if (!hasTrace) {
    return jsxs('div', {
      className: 'hw-inspector',
      children: [
        jsx('p', {
          className: 'hw-hint',
          children:
            'No trace details are available for this run (recorded before v0.3.1 or without trace capture).',
        }),
        sourceErrors.length > 0
          ? jsxs('div', {
              className: 'hw-inspector-block',
              children: [
                jsx('h4', { className: 'hw-inspector-title', children: 'Source Errors' }),
                jsx('ul', {
                  className: 'hw-error-list',
                  children: sourceErrors.map((errItem, idx) =>
                    jsx('li', { children: formatSourceError(errItem) }, `empty-err-${idx}`)
                  ),
                }),
              ],
            })
          : null,
      ],
    })
  }

  const triage = trace.triage && typeof trace.triage === 'object' ? trace.triage : {}
  const delivery = trace.delivery && typeof trace.delivery === 'object' ? trace.delivery : {}
  const items = Array.isArray(trace.items) ? trace.items : []
  const fetchedCount =
    typeof trace.fetched_count === 'number' ? trace.fetched_count : items.length
  const sourcesPolled = Array.isArray(trace.sources_polled) ? trace.sources_polled : []
  const dueTimers = Array.isArray(trace.due_timers) ? trace.due_timers : []
  const selectedIds = Array.isArray(triage.selected_item_ids) ? triage.selected_item_ids : []
  const remindBeforeMap =
    triage.remind_before &&
    typeof triage.remind_before === 'object' &&
    !Array.isArray(triage.remind_before)
      ? triage.remind_before
      : {}
  const remindBeforeEntries = Object.entries(remindBeforeMap).filter(
    ([, offsets]) => Array.isArray(offsets) && offsets.length > 0
  )

  return jsxs('div', {
    className: 'hw-inspector',
    children: [
      /* Decision & Triage */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', { className: 'hw-inspector-title', children: 'Decision & Triage' }),
              jsx(Badge, {
                variant: decisionVariant(detail.decision),
                children: detail.decision || 'unknown',
              }),
            ],
          }),
          triage.ran
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Triage: ' }),
                      'ran',
                    ],
                  }),
                  triage.mode
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Mode: ' }),
                          jsx(Badge, { variant: 'outline', children: String(triage.mode) }),
                        ],
                      })
                    : null,
                  triage.model
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Model: ' }),
                          jsx('code', {
                            className: 'hw-mono hw-code-pill',
                            children: String(triage.model),
                          }),
                        ],
                      })
                    : null,
                  triage.provider
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Provider: ' }),
                          jsx('code', {
                            className: 'hw-mono hw-code-pill',
                            children: String(triage.provider),
                          }),
                        ],
                      })
                    : null,
                  jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Notify: ' }),
                      triage.notify === null || triage.notify === undefined
                        ? 'error'
                        : triage.notify
                          ? 'true'
                          : 'false',
                    ],
                  }),
                  triage.urgency
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Urgency: ' }),
                          jsx(Badge, { variant: 'secondary', children: String(triage.urgency) }),
                        ],
                      })
                    : null,
                ],
              })
            : jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', {
                    className: 'hw-meta-label',
                    children: 'Triage skipped:',
                  }),
                  jsx(Badge, {
                    variant: 'outline',
                    children: triage.skipped_reason || 'skipped',
                  }),
                ],
              }),
          triage.workspace_dir
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Workspace:' }),
                  jsx('code', {
                    className: 'hw-mono hw-code-pill',
                    children: String(triage.workspace_dir),
                  }),
                ],
              })
            : null,
          triage.reason
            ? jsxs('p', {
                className: 'hw-inspector-reason',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Reason: ' }),
                  String(triage.reason),
                ],
              })
            : null,
          selectedIds.length > 0
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Selected items:' }),
                  ...selectedIds.map((id, idx) =>
                    jsx(
                      'code',
                      { className: 'hw-mono hw-code-pill', children: String(id) },
                      `sel-${idx}-${id}`
                    )
                  ),
                ],
              })
            : null,
          remindBeforeEntries.length > 0
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Remind Before:' }),
                  ...remindBeforeEntries.map(([itemId, offsets], idx) =>
                    jsx(
                      'code',
                      {
                        className: 'hw-mono hw-code-pill',
                        children: `${itemId} → ${offsets.join(', ')}`,
                      },
                      `rb-${idx}-${itemId}`
                    )
                  ),
                ],
              })
            : null,
        ],
      }),

      /* Fetched Inbox Items */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Fetched Inbox Items (${fetchedCount})`,
              }),
              sourcesPolled.length > 0
                ? jsx('span', {
                    className: 'hw-hint',
                    children: `Sources: ${sourcesPolled.join(', ')}`,
                  })
                : null,
            ],
          }),
          items.length === 0
            ? jsx('span', { className: 'hw-hint', children: 'No Inbox items fetched during this run.' })
            : jsxs('div', {
                className: 'hw-inspector-items',
                children: [
                  ...items.map((item, idx) => {
                    const canExplain = Boolean(onExplainItem && item.source && item.item_id)
                    const isSelected = Boolean(
                      selectedItem &&
                        selectedItem.source === item.source &&
                        selectedItem.itemId === item.item_id
                    )
                    const itemClass = canExplain
                      ? isSelected
                        ? 'hw-inspector-item hw-inspector-item-clickable hw-inspector-item-selected'
                        : 'hw-inspector-item hw-inspector-item-clickable'
                      : 'hw-inspector-item'
                    return jsxs(
                      'div',
                      {
                        className: itemClass,
                        role: canExplain ? 'button' : undefined,
                        tabIndex: canExplain ? 0 : undefined,
                        'aria-expanded': canExplain ? isSelected : undefined,
                        title: canExplain ? 'Click to inspect item Why timeline' : undefined,
                        onClick: canExplain ? () => handleItemClick(item) : undefined,
                        onKeyDown: canExplain
                          ? (e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                handleItemClick(item)
                              }
                            }
                          : undefined,
                        children: [
                          jsxs('div', {
                            className: 'hw-inspector-item-main',
                            children: [
                              jsx(Badge, {
                                variant: itemStatusVariant(item.status),
                                children:
                                  item.status === 'remind_due' && item.remind_before_triggered
                                    ? `remind_due (${item.remind_before_triggered})`
                                    : item.status || 'unknown',
                              }),
                              jsx(Badge, {
                                variant: 'outline',
                                children: item.source || 'source',
                              }),
                              jsx('span', {
                                className: 'hw-inspector-item-title',
                                children: item.title || item.item_id || '(untitled)',
                              }),
                              item.unread === true
                                ? jsx(Badge, { variant: 'default', children: 'unread' })
                                : null,
                            ],
                          }),
                          jsxs('div', {
                            className: 'hw-inspector-item-meta',
                            children: [
                              item.timestamp
                                ? jsx('span', { children: formatTimestamp(item.timestamp) })
                                : null,
                              item.snapshot_hash
                                ? jsx('code', {
                                    className: 'hw-mono',
                                    children: String(item.snapshot_hash),
                                  })
                                : null,
                              canExplain
                                ? jsx('span', {
                                    className: isSelected
                                      ? 'hw-explain-affordance hw-explain-affordance-active'
                                      : 'hw-explain-affordance',
                                    'aria-hidden': 'true',
                                    children: isSelected ? 'Why ▾' : 'Why ▸',
                                  })
                                : null,
                            ],
                          }),
                        ],
                      },
                      `${item.source || 'src'}-${item.item_id || idx}-${idx}`
                    )
                  }),
                  selectedItem
                    ? jsx(ItemExplainDrawer, {
                        source: selectedItem.source,
                        itemId: selectedItem.itemId,
                        title: selectedItem.title,
                        data: explainData,
                        loading: explainLoading,
                        error: explainError,
                        onClose: clearItemExplain,
                        onRetry: () =>
                          void loadItemExplain(
                            selectedItem.source,
                            selectedItem.itemId,
                            selectedItem.title
                          ),
                      })
                    : null,
                  fetchedCount > items.length
                    ? jsx('span', {
                        className: 'hw-hint',
                        children: `Showing first ${items.length} of ${fetchedCount} fetched items.`,
                      })
                    : null,
                ],
              }),
        ],
      }),

      /* Due Timers (if non-empty) */
      dueTimers.length > 0
        ? jsxs('div', {
            className: 'hw-inspector-block',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Due Timers (${dueTimers.length})`,
              }),
              jsx('div', {
                className: 'hw-inspector-items',
                children: dueTimers.map((timer, idx) => {
                  const linked =
                    timer && timer.linked_item && typeof timer.linked_item === 'object'
                      ? timer.linked_item
                      : null
                  return jsxs(
                    'div',
                    {
                      className: 'hw-inspector-item',
                      children: [
                        jsx('span', {
                          className: 'hw-inspector-item-title',
                          children: timer.title || timer.id,
                        }),
                        jsxs('div', {
                          className: 'hw-inspector-item-meta',
                          children: [
                            jsx('span', { children: `Due: ${formatTimestamp(timer.due_at)}` }),
                            jsx('code', { className: 'hw-mono', children: String(timer.id) }),
                          ],
                        }),
                        linked && linked.source && linked.item_id
                          ? jsxs('div', {
                              className: 'hw-inspector-item-meta',
                              children: [
                                jsx('span', { children: `Item: ${linked.source}` }),
                                jsx('code', {
                                  className: 'hw-mono',
                                  children: String(linked.item_id),
                                }),
                                linked.title
                                  ? jsx('span', { children: String(linked.title) })
                                  : linked.found === false
                                    ? jsx('span', { children: 'Reference only' })
                                    : null,
                              ],
                            })
                          : null,
                      ],
                    },
                    `timer-${timer.id || idx}`
                  )
                }),
              }),
            ],
          })
        : null,

      /* Source Errors (if non-empty) */
      sourceErrors.length > 0
        ? jsxs('div', {
            className: 'hw-inspector-block',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Source Errors (${sourceErrors.length})`,
              }),
              jsx('ul', {
                className: 'hw-error-list',
                children: sourceErrors.map((errItem, idx) =>
                  jsx('li', { children: formatSourceError(errItem) }, `detail-err-${idx}`)
                ),
              }),
            ],
          })
        : null,

      /* Delivery */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', { className: 'hw-inspector-title', children: 'Delivery' }),
              delivery.payload_preview
                ? jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    onClick: () => setShowPayload((prev) => !prev),
                    children: showPayload ? 'Hide Payload Preview' : 'Show Payload Preview',
                  })
                : null,
            ],
          }),
          jsxs('div', {
            className: 'hw-inspector-kv',
            children: [
              jsxs('span', {
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Attempted: ' }),
                  delivery.attempted ? 'yes' : 'no',
                ],
              }),
              jsxs('span', {
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Delivered: ' }),
                  delivery.delivered ? 'yes' : 'no',
                ],
              }),
              delivery.digest_hash
                ? jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Digest: ' }),
                      jsx('code', {
                        className: 'hw-mono hw-code-pill',
                        children: String(delivery.digest_hash),
                      }),
                    ],
                  })
                : null,
            ],
          }),
          showPayload && delivery.payload_preview
            ? jsx('pre', {
                className: 'hw-inspector-pre',
                children: String(delivery.payload_preview),
              })
            : null,
        ],
      }),
    ],
  })
}
