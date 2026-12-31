import { Checkbox, Input, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function NotionSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
      jsx(JsonObjectField, {
        label: 'filter (optional JSON)',
        placeholder: '{"property": "Status", "status": {"does_not_equal": "Done"}}',
        value: draft.notionFilter,
        onChange: (e) => updateDraft({ notionFilter: e.target.value }),
        validationLabel: 'Notion filter',
        ariaLabel: `Notion filter JSON for ${routeId}`,
      }),
      jsx(JsonObjectField, {
        label: 'lifecycle_map (optional JSON)',
        placeholder: '{"Done": "completed", "Won\'t Do": "cancelled"}',
        value: draft.notionLifecycleMap,
        onChange: (e) => updateDraft({ notionLifecycleMap: e.target.value }),
        validationLabel: 'Notion lifecycle_map',
        ariaLabel: `Notion lifecycle_map JSON for ${routeId}`,
      }),
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', {
            className: 'hw-label',
            children: draft.notionConnectorAliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: draft.notionConnectorAlias,
            disabled: Boolean(draft.notionConnectorAliasPinned),
            onChange: (e) => updateDraft({ notionConnectorAlias: e.target.value }),
            'aria-label': `Notion connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: '{}',
        value: draft.notionExtraParams,
        onChange: (e) => updateDraft({ notionExtraParams: e.target.value }),
        validationLabel: 'Notion extra_params',
        ariaLabel: `Notion extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
