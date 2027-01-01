import { Input } from '@hermes/plugin-sdk'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'
import { JsonObjectField } from '../JsonObjectField.mjs'

export function HostedConnectorFooter({
  routeId,
  sourceLabel,
  aliasValue,
  aliasPinned,
  onAliasChange,
  extraParamsValue,
  extraParamsPlaceholder = '{}',
  onExtraParamsChange,
}) {
  return jsxs(Fragment, {
    children: [
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', {
            className: 'hw-label',
            children: aliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: aliasValue,
            disabled: Boolean(aliasPinned),
            onChange: onAliasChange,
            'aria-label': `${sourceLabel} connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: extraParamsPlaceholder,
        value: extraParamsValue,
        onChange: onExtraParamsChange,
        validationLabel: `${sourceLabel} extra_params`,
        ariaLabel: `${sourceLabel} extra_params JSON for ${routeId}`,
      }),
    ],
  })
}
