import { Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { parseJsonObject } from '../../formatters.mjs'

export function JsonObjectField({
  label,
  value,
  onChange,
  placeholder = '{}',
  validationLabel,
  ariaLabel,
  rows = 2,
}) {
  const check = parseJsonObject(String(value ?? ''), validationLabel)
  const textareaProps = {
    rows,
    className: 'hw-json-textarea',
    placeholder,
    value,
    onChange,
  }
  if (ariaLabel) {
    textareaProps['aria-label'] = ariaLabel
  }

  return jsxs('label', {
    className: 'hw-field',
    children: [
      jsx('span', { className: 'hw-label', children: label }),
      jsx(Textarea, textareaProps),
      check.ok
        ? null
        : jsx('span', {
            className: 'hw-status-err',
            role: 'alert',
            children: check.error,
          }),
    ],
  })
}
