import { Checkbox, Input } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function LinearSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
          jsx('span', {
            className: 'hw-label',
            children: draft.linearConnectorAliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: draft.linearConnectorAlias,
            disabled: Boolean(draft.linearConnectorAliasPinned),
            onChange: (e) => updateDraft({ linearConnectorAlias: e.target.value }),
            'aria-label': `Linear connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: '{}',
        value: draft.linearExtraParams,
        onChange: (e) => updateDraft({ linearExtraParams: e.target.value }),
        validationLabel: 'Linear extra_params',
        ariaLabel: `Linear extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
