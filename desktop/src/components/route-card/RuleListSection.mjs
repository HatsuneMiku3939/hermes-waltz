import { Button, Checkbox, Input, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { normalizeSourceList } from '../../formatters.mjs'
import { CollapsibleSection } from '../CollapsibleSection.mjs'

export function RuleListSection({
  title,
  summary,
  open,
  onToggle,
  nested = false,
  description,
  emptyText,
  addLabel,
  itemLabel,
  keyPrefix,
  sourceKeyPrefix,
  maxCount,
  maxTitleLength,
  maxInstructionLength,
  titlePlaceholder,
  instructionPlaceholder,
  routeId,
  rules,
  allSourceOptions,
  customSources,
  onAdd,
  onUpdate,
  onToggleSource,
  onRemove,
}) {
  return jsxs(CollapsibleSection, {
    nested,
    title,
    summary,
    open,
    onToggle,
    children: [
      jsx('span', {
        className: 'hw-hint',
        children: description,
      }),
      rules.length === 0
        ? jsx('p', {
            className: 'hw-hint',
            children: emptyText,
          })
        : jsx('div', {
            className: 'hw-connector-list',
            children: rules.map((item, idx) =>
              jsxs(
                'div',
                {
                  className: 'hw-connector-card',
                  children: [
                    jsxs('div', {
                      className: 'hw-connector-card-head',
                      children: [
                        jsxs('label', {
                          className: 'hw-checkbox-row',
                          children: [
                            jsx(Checkbox, {
                              checked: Boolean(item.enabled),
                              onCheckedChange: (val) => onUpdate(idx, { enabled: Boolean(val) }),
                              'aria-label': `Enable ${itemLabel} ${
                                item.title || idx + 1
                              } for ${routeId}`,
                            }),
                            jsx('span', { children: 'Enabled' }),
                          ],
                        }),
                        jsx(Button, {
                          type: 'button',
                          size: 'sm',
                          variant: 'outline',
                          onClick: () => onRemove(idx),
                          children: 'Remove',
                        }),
                      ],
                    }),
                    jsxs('label', {
                      className: 'hw-field',
                      children: [
                        jsx('span', { className: 'hw-label', children: 'Title' }),
                        jsx(Input, {
                          type: 'text',
                          maxLength: maxTitleLength,
                          placeholder: titlePlaceholder,
                          value: item.title,
                          onChange: (e) => onUpdate(idx, { title: e.target.value }),
                          'aria-label': `${itemLabel} ${idx + 1} title for ${routeId}`,
                        }),
                      ],
                    }),
                    (() => {
                      const selectedSources = Array.isArray(item.sources) ? item.sources : []
                      const sourceFilterOptions = normalizeSourceList([
                        ...allSourceOptions,
                        ...customSources.map((entry) => entry.name),
                        ...selectedSources,
                      ])
                      return jsxs('div', {
                        className: 'hw-field',
                        children: [
                          jsxs('div', {
                            className: 'hw-field-label-row',
                            children: [
                              jsx('span', { className: 'hw-label', children: 'Sources' }),
                              selectedSources.length === 0
                                ? jsx('span', {
                                    className: 'hw-hint',
                                    children: 'All sources',
                                  })
                                : null,
                            ],
                          }),
                          jsx('div', {
                            className: 'hw-source-list',
                            children: sourceFilterOptions.map((sourceName) => {
                              const checked = selectedSources.includes(sourceName)
                              return jsxs(
                                'label',
                                {
                                  className: 'hw-source-chip hw-source-chip-sm',
                                  children: [
                                    jsx(Checkbox, {
                                      checked,
                                      onCheckedChange: (val) =>
                                        onToggleSource(idx, sourceName, Boolean(val)),
                                      'aria-label': `Filter ${itemLabel} ${
                                        item.title || idx + 1
                                      } to source ${sourceName} for ${routeId}`,
                                    }),
                                    jsx('span', { children: sourceName }),
                                  ],
                                },
                                `${sourceKeyPrefix}-${item.id || idx}-src-${sourceName}`
                              )
                            }),
                          }),
                        ],
                      })
                    })(),
                    jsxs('label', {
                      className: 'hw-field',
                      children: [
                        jsx('span', { className: 'hw-label', children: 'Instruction' }),
                        jsx(Textarea, {
                          rows: 3,
                          maxLength: maxInstructionLength,
                          placeholder: instructionPlaceholder,
                          value: item.instruction,
                          onChange: (e) => onUpdate(idx, { instruction: e.target.value }),
                          'aria-label': `${itemLabel} ${idx + 1} instruction for ${routeId}`,
                        }),
                        jsx('span', {
                          className: 'hw-char-count',
                          children: `${item.instruction.length} / ${maxInstructionLength}`,
                        }),
                      ],
                    }),
                  ],
                },
                item.id || `${keyPrefix}-${idx}`
              )
            ),
          }),
      jsxs('div', {
        className: 'hw-status-bar',
        children: [
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            disabled: rules.length >= maxCount,
            onClick: onAdd,
            children: addLabel,
          }),
          jsx('span', {
            className: 'hw-hint',
            children: `${rules.length} / ${maxCount} rules`,
          }),
        ],
      }),
    ],
  })
}
