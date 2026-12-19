import { Badge, Button, host } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import { EMPTY_MODEL_OPTIONS } from '../constants.mjs'
import { normalizeModelOptions } from '../drafts.mjs'
import { errorMessage, normalizeSourceList } from '../formatters.mjs'
import { installStyles } from '../styles.mjs'
import { OperatorDocsPanel } from './OperatorDocsPanel.mjs'
import { RouteCard } from './RouteCard.mjs'

export function WaltzPage({ ctx }) {
  const [overview, setOverview] = useState(null)
  const [modelOptions, setModelOptions] = useState(EMPTY_MODEL_OPTIONS)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState(null)
  const [showDocs, setShowDocs] = useState(false)
  const [refreshNonce, setRefreshNonce] = useState(0)

  useEffect(() => {
    installStyles()
  }, [])

  const loadModelOptions = useCallback(async () => {
    if (!host || typeof host.request !== 'function') {
      return
    }
    try {
      const res = await host.request('model.options', {})
      setModelOptions(normalizeModelOptions(res))
    } catch {
      // Degrade gracefully on older or offline hosts without breaking the page.
    }
  }, [])

  const loadOverview = useCallback(
    async (isInitial) => {
      if (isInitial) {
        setLoading(true)
      } else {
        setRefreshing(true)
      }
      setError(null)
      void loadModelOptions()
      try {
        const data = await ctx.rest('/overview')
        setOverview(data)
        setRefreshNonce((prev) => prev + 1)
      } catch (err) {
        setError(errorMessage(err, 'Failed to load Hermes Waltz overview.'))
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [ctx, loadModelOptions]
  )

  useEffect(() => {
    void loadOverview(true)
  }, [loadOverview])

  const routes = overview && Array.isArray(overview.routes) ? overview.routes : []
  const availableSources =
    overview && Array.isArray(overview.available_sources) ? overview.available_sources : []
  const dbPath = overview ? overview.db_path : null

  return jsx('div', {
    className: 'hw-page',
    children: jsxs('div', {
      className: 'hw-container',
      children: [
        /* Header Bar */
        jsxs('header', {
          className: 'hw-header',
          children: [
            jsxs('div', {
              className: 'hw-header-left',
              children: [
                jsxs('div', {
                  className: 'hw-title-row',
                  children: [
                    jsx('h1', { className: 'hw-title', children: 'Hermes Waltz' }),
                    !overview
                      ? null
                      : jsx(Badge, {
                          variant: dbPath ? 'secondary' : 'outline',
                          className: 'hw-mono hw-db-badge',
                          title: dbPath || 'Database not initialized yet',
                          children: jsx('span', {
                            className: 'hw-db-badge-text',
                            children: dbPath ? `DB: ${dbPath}` : 'Not initialized yet',
                          }),
                        }),
                  ],
                }),
                jsx('p', {
                  className: 'hw-subtitle',
                  children:
                    'Configure proactive routes, Inbox sources, quiet hours, triage policy, and follow-up timers.',
                }),
              ],
            }),
            jsxs('div', {
              className: 'hw-header-actions',
              children: [
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: showDocs ? 'default' : 'outline',
                  onClick: () => setShowDocs((prev) => !prev),
                  children: showDocs ? 'Hide Operator Skill' : 'Operator Skill (SKILL.md)',
                }),
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: 'outline',
                  disabled: loading || refreshing,
                  onClick: () => void loadOverview(false),
                  children: refreshing ? 'Refreshing…' : 'Refresh',
                }),
              ],
            }),
          ],
        }),

        /* Collapsible Operator Skill (SKILL.md) Panel */
        showDocs
          ? jsx(OperatorDocsPanel, {
              ctx,
              onClose: () => setShowDocs(false),
            })
          : null,

        /* Error Banner */
        error
          ? jsxs('div', {
              className: 'hw-alert-box',
              role: 'alert',
              children: [
                jsx('span', {
                  className: 'hw-status-err',
                  children: `Failed to load Hermes Waltz data: ${error}`,
                }),
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: 'outline',
                  onClick: () => void loadOverview(false),
                  children: 'Retry',
                }),
              ],
            })
          : null,

        /* Body: Loading, Empty State, or Route Cards */
        loading && !overview
          ? jsx('p', { className: 'hw-subtitle', children: 'Loading Hermes Waltz routes…' })
          : routes.length === 0
            ? jsxs('section', {
                className: 'hw-empty',
                children: [
                  jsx('h2', { className: 'hw-empty-title', children: 'No bound Waltz routes yet' }),
                  jsxs('p', {
                    className: 'hw-empty-body',
                    children: [
                      'Bind a route inside any active Hermes chat channel (Discord, Telegram, Hermes Web, or CLI) by running ',
                      jsx('code', { className: 'hw-mono hw-code-pill', children: 'waltz_bind' }),
                      ' (for example: ',
                      jsx('code', {
                        className: 'hw-mono hw-code-pill',
                        children: 'waltz_bind(route_id="personal", sources=["googlecalendar", "gmail"])',
                      }),
                      '). Once bound, your routes will appear here for live configuration.',
                    ],
                  }),
                ],
              })
            : routes.map((entry) =>
                jsx(
                  RouteCard,
                  {
                    ctx,
                    entry,
                    availableSources,
                    modelOptions,
                    onRefresh: () => loadOverview(false),
                    refreshNonce,
                  },
                  entry.route && entry.route.route_id ? entry.route.route_id : 'route'
                )
              ),
      ],
    }),
  })
}
