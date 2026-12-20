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
  gtEnabled,
  linearEnabled,
  notionEnabled,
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

      gtEnabled
        ? jsxs('div', {
            className: 'hw-subpanel',
            children: [
              jsx('h4', {
                className: 'hw-subpanel-title',
                children: 'googletasks config',
              }),
              jsxs('div', {
                className: 'hw-field-grid-2',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'show_completed' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.gtShowCompleted),
                            onCheckedChange: (val) =>
                              updateDraft({ gtShowCompleted: Boolean(val) }),
                            'aria-label': `Google Tasks show_completed for ${routeId}`,
                          }),
                          jsx('span', { children: 'Include completed tasks' }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'show_assigned' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.gtShowAssigned),
                            onCheckedChange: (val) =>
                              updateDraft({ gtShowAssigned: Boolean(val) }),
                            'aria-label': `Google Tasks show_assigned for ${routeId}`,
                          }),
                          jsx('span', { children: 'Include assigned tasks' }),
                        ],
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
                      jsx('span', { className: 'hw-label', children: 'due_lookahead_days' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 365,
                        step: 1,
                        placeholder: 'optional (omits undated tasks when set)',
                        value: draft.gtDueLookaheadDays,
                        onChange: (e) => updateDraft({ gtDueLookaheadDays: e.target.value }),
                        'aria-label': `Google Tasks due_lookahead_days for ${routeId}`,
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
                        value: draft.gtMaxResults,
                        onChange: (e) => updateDraft({ gtMaxResults: e.target.value }),
                        'aria-label': `Google Tasks max_results for ${routeId}`,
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
                    children: 'tasklist_filter (comma or newline separated)',
                  }),
                  jsx(Textarea, {
                    rows: 2,
                    placeholder: 'Work\nPersonal (leave empty for all lists)',
                    value: draft.gtTasklistFilter,
                    onChange: (e) => updateDraft({ gtTasklistFilter: e.target.value }),
                    'aria-label': `Google Tasks tasklist_filter for ${routeId}`,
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
                            checked: Boolean(draft.gtTrackVanished),
                            onCheckedChange: (val) =>
                              updateDraft({ gtTrackVanished: Boolean(val) }),
                            'aria-label': `Google Tasks track_vanished for ${routeId}`,
                          }),
                          jsx('span', { children: 'Refetch completed or deleted tasks' }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 50,
                        step: 1,
                        value: draft.gtMaxRefetchPerPoll,
                        onChange: (e) => updateDraft({ gtMaxRefetchPerPoll: e.target.value }),
                        'aria-label': `Google Tasks max_refetch_per_poll for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'extra_params (JSON)' }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{}',
                    value: draft.gtExtraParams,
                    onChange: (e) => updateDraft({ gtExtraParams: e.target.value }),
                    'aria-label': `Google Tasks extra_params JSON for ${routeId}`,
                  }),
                  (() => {
                    const check = parseJsonObject(draft.gtExtraParams, 'Google Tasks extra_params')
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

      linearEnabled
        ? jsxs('div', {
            className: 'hw-subpanel',
            children: [
              jsx('h4', {
                className: 'hw-subpanel-title',
                children: 'linear config',
              }),
              jsxs('div', {
                className: 'hw-field-grid-3',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'assignee_id' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'me (empty for all)',
                        value: draft.linearAssigneeId,
                        onChange: (e) => updateDraft({ linearAssigneeId: e.target.value }),
                        'aria-label': `Linear assignee_id for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'project_id' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'optional project UUID',
                        value: draft.linearProjectId,
                        onChange: (e) => updateDraft({ linearProjectId: e.target.value }),
                        'aria-label': `Linear project_id for ${routeId}`,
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
                        value: draft.linearMaxResults,
                        onChange: (e) => updateDraft({ linearMaxResults: e.target.value }),
                        'aria-label': `Linear max_results for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-3',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'exclude_completed' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.linearExcludeCompleted),
                            onCheckedChange: (val) =>
                              updateDraft({ linearExcludeCompleted: Boolean(val) }),
                            'aria-label': `Linear exclude_completed for ${routeId}`,
                          }),
                          jsx('span', { children: 'Skip completed/canceled' }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                      jsxs('span', {
                        className: 'hw-checkbox-row',
                        children: [
                          jsx(Checkbox, {
                            checked: Boolean(draft.linearTrackVanished),
                            onCheckedChange: (val) =>
                              updateDraft({ linearTrackVanished: Boolean(val) }),
                            'aria-label': `Linear track_vanished for ${routeId}`,
                          }),
                          jsx('span', { children: 'Refetch vanished issues' }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 50,
                        step: 1,
                        value: draft.linearMaxRefetchPerPoll,
                        onChange: (e) => updateDraft({ linearMaxRefetchPerPoll: e.target.value }),
                        'aria-label': `Linear max_refetch_per_poll for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'extra_params (JSON)' }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{}',
                    value: draft.linearExtraParams,
                    onChange: (e) => updateDraft({ linearExtraParams: e.target.value }),
                    'aria-label': `Linear extra_params JSON for ${routeId}`,
                  }),
                  (() => {
                    const check = parseJsonObject(draft.linearExtraParams, 'Linear extra_params')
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

      notionEnabled
        ? jsxs('div', {
            className: 'hw-subpanel',
            children: [
              jsx('h4', {
                className: 'hw-subpanel-title',
                children: 'notion config',
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', {
                    className: 'hw-label',
                    children: 'database_ids (required, one UUID or Notion URL per line)',
                  }),
                  jsx(Textarea, {
                    rows: 2,
                    placeholder: 'https://www.notion.so/workspace/Tasks-260beeb057b480dfacc9c3620f730dee',
                    value: draft.notionDatabaseIds,
                    onChange: (e) => updateDraft({ notionDatabaseIds: e.target.value }),
                    'aria-label': `Notion database_ids for ${routeId}`,
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-3',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'sort_timestamp' }),
                      jsxs('select', {
                        className: 'hw-select',
                        value: draft.notionSortTimestamp,
                        onChange: (e) => updateDraft({ notionSortTimestamp: e.target.value }),
                        'aria-label': `Notion sort_timestamp for ${routeId}`,
                        children: [
                          jsx('option', { value: 'last_edited_time', children: 'last_edited_time' }),
                          jsx('option', { value: 'created_time', children: 'created_time' }),
                        ],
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
                        value: draft.notionMaxResults,
                        onChange: (e) => updateDraft({ notionMaxResults: e.target.value }),
                        'aria-label': `Notion max_results for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
                      jsx(Input, {
                        type: 'number',
                        min: 1,
                        max: 50,
                        step: 1,
                        value: draft.notionMaxRefetchPerPoll,
                        onChange: (e) => updateDraft({ notionMaxRefetchPerPoll: e.target.value }),
                        'aria-label': `Notion max_refetch_per_poll for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-field-grid-3',
                children: [
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'title_property' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'auto-detect title',
                        value: draft.notionTitleProperty,
                        onChange: (e) => updateDraft({ notionTitleProperty: e.target.value }),
                        'aria-label': `Notion title_property for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'status_property' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'e.g. Status',
                        value: draft.notionStatusProperty,
                        onChange: (e) => updateDraft({ notionStatusProperty: e.target.value }),
                        'aria-label': `Notion status_property for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'due_property' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'e.g. Due Date',
                        value: draft.notionDueProperty,
                        onChange: (e) => updateDraft({ notionDueProperty: e.target.value }),
                        'aria-label': `Notion due_property for ${routeId}`,
                      }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                  jsxs('span', {
                    className: 'hw-checkbox-row',
                    children: [
                      jsx(Checkbox, {
                        checked: Boolean(draft.notionTrackVanished),
                        onCheckedChange: (val) =>
                          updateDraft({ notionTrackVanished: Boolean(val) }),
                        'aria-label': `Notion track_vanished for ${routeId}`,
                      }),
                      jsx('span', { children: 'Refetch rows that leave the query window' }),
                    ],
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'filter (optional JSON)' }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{"property": "Status", "status": {"does_not_equal": "Done"}}',
                    value: draft.notionFilter,
                    onChange: (e) => updateDraft({ notionFilter: e.target.value }),
                    'aria-label': `Notion filter JSON for ${routeId}`,
                  }),
                  (() => {
                    if (!String(draft.notionFilter ?? '').trim()) {
                      return null
                    }
                    const check = parseJsonObject(draft.notionFilter, 'Notion filter')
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
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'extra_params (JSON)' }),
                  jsx(Textarea, {
                    rows: 2,
                    className: 'hw-json-textarea',
                    placeholder: '{}',
                    value: draft.notionExtraParams,
                    onChange: (e) => updateDraft({ notionExtraParams: e.target.value }),
                    'aria-label': `Notion extra_params JSON for ${routeId}`,
                  }),
                  (() => {
                    const check = parseJsonObject(draft.notionExtraParams, 'Notion extra_params')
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
