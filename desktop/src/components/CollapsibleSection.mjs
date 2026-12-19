import { jsx, jsxs } from 'react/jsx-runtime'

export function CollapsibleSection({
  title,
  summary,
  summaryTone = 'muted',
  open,
  onToggle,
  nested = false,
  children,
}) {
  const containerClass = nested ? 'hw-collapsible hw-collapsible-nested' : 'hw-collapsible'
  const summaryClass =
    summaryTone === 'warn'
      ? 'hw-collapsible-summary hw-collapsible-summary-warn'
      : 'hw-collapsible-summary'

  return jsxs('section', {
    className: containerClass,
    children: [
      jsxs('button', {
        type: 'button',
        className: 'hw-collapsible-trigger',
        'aria-expanded': Boolean(open),
        onClick: onToggle,
        children: [
          jsxs('span', {
            className: 'hw-collapsible-left',
            children: [
              jsx('span', {
                className: 'hw-collapsible-chevron',
                'aria-hidden': 'true',
                children: open ? '▾' : '▸',
              }),
              jsx('span', {
                className: 'hw-collapsible-title',
                children: title,
              }),
            ],
          }),
          summary
            ? jsx('span', {
                className: summaryClass,
                title: String(summary),
                children: summary,
              })
            : null,
        ],
      }),
      open
        ? Array.isArray(children)
          ? jsxs('div', {
              className: 'hw-collapsible-body',
              children,
            })
          : jsx('div', {
              className: 'hw-collapsible-body',
              children,
            })
        : null,
    ],
  })
}
