import { Checkbox, Input } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function GmailSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
            children: draft.gmailConnectorAliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: draft.gmailConnectorAlias,
            disabled: Boolean(draft.gmailConnectorAliasPinned),
            onChange: (e) => updateDraft({ gmailConnectorAlias: e.target.value }),
            'aria-label': `Gmail connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: '{"include_spam_trash": false}',
        value: draft.gmailExtraParams,
        onChange: (e) => updateDraft({ gmailExtraParams: e.target.value }),
        validationLabel: 'Gmail extra_params',
        ariaLabel: `Gmail extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
