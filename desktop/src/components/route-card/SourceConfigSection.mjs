import { Checkbox, Input, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { parseJsonObject } from '../../formatters.mjs'
import { CollapsibleSection } from '../CollapsibleSection.mjs'
import { CustomConnectorsSection } from './CustomConnectorsSection.mjs'

export function SourceConfigSection({
  routeId,
  draft,
  updateDraft,
  allSourceOptions,
  toggleSource,
  gmailEnabled,
  gcalEnabled,
  inboxSourcesSummary,
  customConnectorsSummary,
  sectionsOpen,
  toggleSection,
  updateCustomSource,
  removeCustomSource,
  newConnector,
  setNewConnector,
  connectorFeedback,
  setConnectorFeedback,
  handleAddConnectorSource,
}) {
  return jsxs(CollapsibleSection, {
    title: 'Inbox Sources',
    summary: inboxSourcesSummary,
    open: sectionsOpen.inboxSources,
    onToggle: () => toggleSection('inboxSources'),
    children: [
      jsx('div', {
        className: 'hw-source-list',
        children: allSourceOptions.map((sourceName) => {
          const checked = draft.sources.includes(sourceName)
          return jsxs(
            'label',
            {
              className: 'hw-source-chip',
              children: [
                jsx(Checkbox, {
                  checked,
                  onCheckedChange: (val) => toggleSource(sourceName, Boolean(val)),
                  'aria-label': `Enable ${sourceName} for ${routeId}`,
                }),
                jsx('span', { children: sourceName }),
              ],
            },
            sourceName
          )
        }),
      }),

      gcalEnabled
        ? jsxs('div', {
            className: 'hw-subpanel',
            children: [
              jsx('h4', {
                className: 'hw-subpanel-title',
                children: 'googlecalendar config',
              }),
              jsxs('div', {
                className: 'hw-field-grid-3',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'calendar_id' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'primary',
                        value: draft.gcalCalendarId,
                        onChange: (e) => updateDraft({ gcalCalendarId: e.target.value }),
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'lookahead_hours',
                      }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 720,
                        step: 1,
                        value: draft.gcalLookaheadHours,
                        onChange: (e) => updateDraft({ gcalLookaheadHours: e.target.value }),
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'max_results' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 100,
                        step: 1,
                        value: draft.gcalMaxResults,
                        onChange: (e) => updateDraft({ gcalMaxResults: e.target.value }),
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-2',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'single_events' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.gcalSingleEvents),
                            onCheckedChange: (val) =>
                              updateDraft({ gcalSingleEvents: Boolean(val) }),
                            'aria-label': `Expand recurring events (single_events) for ${routeId}`,
                          }),
                          jsx('span', {
                            children: 'Expand recurring series into instances',
                          }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'order_by' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'startTime',
                        value: draft.gcalOrderBy,
                        onChange: (e) => updateDraft({ gcalOrderBy: e.target.value }),
                        'aria-label': `Google Calendar order_by for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-2',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.gcalTrackVanished),
                            onCheckedChange: (val) =>
                              updateDraft({ gcalTrackVanished: Boolean(val) }),
                            'aria-label': `Track vanished events (track_vanished) for ${routeId}`,
                          }),
                          jsx('span', {
                            children: 'Refetch events that leave the poll window',
                          }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'max_refetch_per_poll',
                      }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 50,
                        step: 1,
                        placeholder: '10',
                        value: draft.gcalMaxRefetchPerPoll,
                        onChange: (e) => updateDraft({ gcalMaxRefetchPerPoll: e.target.value }),
                        'aria-label': `Google Calendar max_refetch_per_poll for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', {
                    className: 'hw-label',
                    children: 'extra_params (JSON)',
                  }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{"showDeleted": false}',
                    value: draft.gcalExtraParams,
                    onChange: (e) => updateDraft({ gcalExtraParams: e.target.value }),
                    'aria-label': `Google Calendar extra_params JSON for ${routeId}`,
                  }),
                  (() => {
                    const check = parseJsonObject(
                      draft.gcalExtraParams,
                      'Google Calendar extra_params'
                    )
                    return check.ok
                      ? null
                      : jsx('span', {
                          className: 'hw-status-err',
                          role: 'alert',
                          children: check.error,
                        })
                  })(),
                ],
              }),
            ],
          })
        : null,

      gmailEnabled
        ? jsxs('div', {
            className: 'hw-subpanel',
            children: [
              jsx('h4', {
                className: 'hw-subpanel-title',
                children: 'gmail config',
              }),
              jsxs('div', {
                className: 'hw-field-grid-2',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'query' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'in:inbox is:unread',
                        value: draft.gmailQuery,
                        onChange: (e) => updateDraft({ gmailQuery: e.target.value }),
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'max_results' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 100,
                        step: 1,
                        placeholder: '20',
                        value: draft.gmailMaxResults,
                        onChange: (e) => updateDraft({ gmailMaxResults: e.target.value }),
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-2',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.gmailTrackVanished),
                            onCheckedChange: (val) =>
                              updateDraft({ gmailTrackVanished: Boolean(val) }),
                            'aria-label': `Track vanished messages (track_vanished) for ${routeId}`,
                          }),
                          jsx('span', {
                            children: 'Refetch messages that leave the query window',
                          }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'max_refetch_per_poll',
                      }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 50,
                        step: 1,
                        placeholder: '10',
                        value: draft.gmailMaxRefetchPerPoll,
                        onChange: (e) => updateDraft({ gmailMaxRefetchPerPoll: e.target.value }),
                        'aria-label': `Gmail max_refetch_per_poll for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', {
                    className: 'hw-label',
                    children: 'extra_params (JSON)',
                  }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{"include_spam_trash": false}',
                    value: draft.gmailExtraParams,
                    onChange: (e) => updateDraft({ gmailExtraParams: e.target.value }),
                    'aria-label': `Gmail extra_params JSON for ${routeId}`,
                  }),
                  (() => {
                    const check = parseJsonObject(draft.gmailExtraParams, 'Gmail extra_params')
                    return check.ok
                      ? null
                      : jsx('span', {
                          className: 'hw-status-err',
                          role: 'alert',
                          children: check.error,
                        })
                  })(),
                ],
              }),
            ],
          })
        : null,

      jsx(CustomConnectorsSection, {
        summary: customConnectorsSummary,
        open: sectionsOpen.customConnectors,
        onToggle: () => toggleSection('customConnectors'),
        customSources: draft.customSources,
        updateCustomSource,
        removeCustomSource,
        newConnector,
        setNewConnector,
        connectorFeedback,
        setConnectorFeedback,
        handleAddConnectorSource,
      }),
    ],
  })
}
