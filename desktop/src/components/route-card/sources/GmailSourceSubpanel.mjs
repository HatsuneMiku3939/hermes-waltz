import { Checkbox, Input } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { HostedConnectorFooter } from './HostedConnectorFooter.mjs'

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
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Gmail',
        aliasValue: draft.gmailConnectorAlias,
        aliasPinned: draft.gmailConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ gmailConnectorAlias: e.target.value }),
        extraParamsValue: draft.gmailExtraParams,
        extraParamsPlaceholder: '{"include_spam_trash": false}',
        onExtraParamsChange: (e) => updateDraft({ gmailExtraParams: e.target.value }),
      }),
    ],
  })
}
