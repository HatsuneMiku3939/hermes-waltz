import { Checkbox, Input } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function GoogleCalendarSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
            children: draft.gcalConnectorAliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: draft.gcalConnectorAlias,
            disabled: Boolean(draft.gcalConnectorAliasPinned),
            onChange: (e) => updateDraft({ gcalConnectorAlias: e.target.value }),
            'aria-label': `Google Calendar connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: '{"showDeleted": false}',
        value: draft.gcalExtraParams,
        onChange: (e) => updateDraft({ gcalExtraParams: e.target.value }),
        validationLabel: 'Google Calendar extra_params',
        ariaLabel: `Google Calendar extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
