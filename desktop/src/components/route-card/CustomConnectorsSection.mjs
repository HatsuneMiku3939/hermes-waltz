import { Button, Input, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { parseJsonObject } from '../../formatters.mjs'
import { CollapsibleSection } from '../CollapsibleSection.mjs'

export function CustomConnectorsSection({
  summary,
  open,
  onToggle,
  customSources,
  updateCustomSource,
  removeCustomSource,
  newConnector,
  setNewConnector,
  connectorFeedback,
  setConnectorFeedback,
  handleAddConnectorSource,
}) {
  return jsxs(CollapsibleSection, {
    title: 'Custom Connectors',
    summary,
    open,
    onToggle,
    nested: true,
    children: [
      jsx('span', {
        className: 'hw-hint',
        children:
          'Poll additional read-only Hermes connector tools (LIST, GET, FETCH, SEARCH, QUERY, READ). Write/mutation tools are rejected. Click Save Settings to persist changes.',
      }),
      customSources.length === 0
        ? jsx('p', {
            className: 'hw-hint',
            children: 'No custom connectors configured for this route.',
          })
        : jsx('div', {
            className: 'hw-connector-list',
            children: customSources.map((src, idx) => {
              const paramsCheck = parseJsonObject(
                src.paramsText,
                `Custom connector "${src.name || idx + 1}" params`
              )
              return jsxs(
                'div',
                {
                  className: 'hw-connector-card',
                  children: [
                    jsxs('div', {
                      className: 'hw-connector-card-head',
                      children: [
                        jsx('h4', {
                          className: 'hw-subpanel-title',
                          children: src.name || `Custom Connector ${idx + 1}`,
                        }),
                        jsx(Button, {
                          type: 'button',
                          size: 'sm',
                          variant: 'outline',
                          onClick: () => removeCustomSource(idx),
                          children: 'Remove',
                        }),
                      ],
                    }),
                    jsxs('div', {
                      className: 'hw-field-grid-2',
                      children: [
                        jsxs('label', {
                          className: 'hw-field',
                          children: [
                            jsx('span', { className: 'hw-label', children: 'name' }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'github-issues',
                              value: src.name,
                              onChange: (e) => updateCustomSource(idx, { name: e.target.value }),
                            }),
                          ],
                        }),
                        jsxs('label', {
                          className: 'hw-field',
                          children: [
                            jsx('span', { className: 'hw-label', children: 'tool' }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'connectors__github__LIST_ISSUES',
                              value: src.tool,
                              onChange: (e) => updateCustomSource(idx, { tool: e.target.value }),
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
                            jsx('span', {
                              className: 'hw-label',
                              children: 'items_path',
                            }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'data.items',
                              value: src.items_path,
                              onChange: (e) =>
                                updateCustomSource(idx, {
                                  items_path: e.target.value,
                                }),
                            }),
                          ],
                        }),
                        jsxs('label', {
                          className: 'hw-field',
                          children: [
                            jsx('span', {
                              className: 'hw-label',
                              children: 'id_field',
                            }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'id',
                              value: src.id_field,
                              onChange: (e) =>
                                updateCustomSource(idx, {
                                  id_field: e.target.value,
                                }),
                            }),
                          ],
                        }),
                        jsxs('label', {
                          className: 'hw-field',
                          children: [
                            jsx('span', {
                              className: 'hw-label',
                              children: 'title_field',
                            }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'title',
                              value: src.title_field,
                              onChange: (e) =>
                                updateCustomSource(idx, {
                                  title_field: e.target.value,
                                }),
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
                            jsx('span', {
                              className: 'hw-label',
                              children: 'timestamp_field',
                            }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'updated_at',
                              value: src.timestamp_field,
                              onChange: (e) =>
                                updateCustomSource(idx, {
                                  timestamp_field: e.target.value,
                                }),
                            }),
                          ],
                        }),
                        jsxs('label', {
                          className: 'hw-field',
                          children: [
                            jsx('span', {
                              className: 'hw-label',
                              children: 'snippet_field',
                            }),
                            jsx(Input, {
                              type: 'text',
                              placeholder: 'body',
                              value: src.snippet_field,
                              onChange: (e) =>
                                updateCustomSource(idx, {
                                  snippet_field: e.target.value,
                                }),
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
                          children: 'params (JSON)',
                        }),
                        jsx(Textarea, {
                          rows: 2,
                          className: 'hw-json-textarea',
                          placeholder: '{}',
                          value: src.paramsText,
                          onChange: (e) => updateCustomSource(idx, { paramsText: e.target.value }),
                        }),
                        paramsCheck.ok
                          ? null
                          : jsx('span', {
                              className: 'hw-status-err',
                              role: 'alert',
                              children: paramsCheck.error,
                            }),
                      ],
                    }),
                  ],
                },
                `connector-${idx}`
              )
            }),
          }),
      jsxs('div', {
        className: 'hw-subpanel',
        children: [
          jsx('h4', {
            className: 'hw-subpanel-title',
            children: 'Add Custom Connector',
          }),
          jsxs('div', {
            className: 'hw-field-grid-2',
            children: [
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'name' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'github-issues',
                    value: newConnector.name,
                    onChange: (e) => {
                      setConnectorFeedback(null)
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { name: e.target.value })
                      )
                    },
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'tool' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'connectors__github__LIST_ISSUES',
                    value: newConnector.tool,
                    onChange: (e) => {
                      setConnectorFeedback(null)
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { tool: e.target.value })
                      )
                    },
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
                  jsx('span', { className: 'hw-label', children: 'items_path' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'data.items',
                    value: newConnector.items_path,
                    onChange: (e) =>
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { items_path: e.target.value })
                      ),
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'id_field' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'id',
                    value: newConnector.id_field,
                    onChange: (e) =>
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { id_field: e.target.value })
                      ),
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'title_field' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'title',
                    value: newConnector.title_field,
                    onChange: (e) =>
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { title_field: e.target.value })
                      ),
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
                  jsx('span', {
                    className: 'hw-label',
                    children: 'timestamp_field',
                  }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'updated_at',
                    value: newConnector.timestamp_field,
                    onChange: (e) =>
                      setNewConnector((prev) =>
                        Object.assign({}, prev, {
                          timestamp_field: e.target.value,
                        })
                      ),
                  }),
                ],
              }),
              jsxs('label', {
                className: 'hw-field',
                children: [
                  jsx('span', { className: 'hw-label', children: 'snippet_field' }),
                  jsx(Input, {
                    type: 'text',
                    placeholder: 'body',
                    value: newConnector.snippet_field,
                    onChange: (e) =>
                      setNewConnector((prev) =>
                        Object.assign({}, prev, { snippet_field: e.target.value })
                      ),
                  }),
                ],
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'params (JSON)' }),
              jsx(Textarea, {
                rows: 2,
                className: 'hw-json-textarea',
                placeholder: '{"state": "open"}',
                value: newConnector.paramsText,
                onChange: (e) => {
                  setConnectorFeedback(null)
                  setNewConnector((prev) =>
                    Object.assign({}, prev, { paramsText: e.target.value })
                  )
                },
              }),
            ],
          }),
          jsxs('div', {
            className: 'hw-status-bar',
            children: [
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: 'outline',
                onClick: handleAddConnectorSource,
                children: 'Add Custom Connector',
              }),
              connectorFeedback
                ? jsx('span', {
                    role: connectorFeedback.kind === 'error' ? 'alert' : 'status',
                    className:
                      connectorFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                    children: connectorFeedback.text,
                  })
                : null,
            ],
          }),
        ],
      }),
    ],
  })
}
