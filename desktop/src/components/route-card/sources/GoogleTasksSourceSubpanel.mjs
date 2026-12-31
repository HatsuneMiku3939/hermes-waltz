import { Checkbox, Input, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function GoogleTasksSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
          jsx('span', {
            className: 'hw-label',
            children: draft.gtConnectorAliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: draft.gtConnectorAlias,
            disabled: Boolean(draft.gtConnectorAliasPinned),
            onChange: (e) => updateDraft({ gtConnectorAlias: e.target.value }),
            'aria-label': `Google Tasks connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: '{}',
        value: draft.gtExtraParams,
        onChange: (e) => updateDraft({ gtExtraParams: e.target.value }),
        validationLabel: 'Google Tasks extra_params',
        ariaLabel: `Google Tasks extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
