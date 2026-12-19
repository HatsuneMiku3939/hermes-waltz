import { Button } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import { errorMessage } from '../formatters.mjs'

export function OperatorDocsPanel({ ctx, onClose }) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [skillMd, setSkillMd] = useState('')

  const loadSkills = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await ctx.rest('/skills')
      setSkillMd(data && typeof data.skill_md === 'string' ? data.skill_md : '')
    } catch (err) {
      setError(errorMessage(err, 'Failed to load operator skill documentation.'))
    } finally {
      setLoading(false)
    }
  }, [ctx])

  useEffect(() => {
    void loadSkills()
  }, [loadSkills])

  return jsxs('section', {
    className: 'hw-docs-panel',
    'aria-label': 'Operator Skill (SKILL.md)',
    children: [
      jsxs('div', {
        className: 'hw-docs-tabs',
        children: [
          jsx('span', { className: 'hw-card-title', children: 'Operator Skill (SKILL.md)' }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            onClick: onClose,
            children: 'Hide',
          }),
        ],
      }),
      loading
        ? jsx('p', { className: 'hw-subtitle', children: 'Loading SKILL.md…' })
        : error
          ? jsxs('div', {
              className: 'hw-status-bar',
              children: [
                jsx('span', { className: 'hw-status-err', role: 'alert', children: error }),
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: 'outline',
                  onClick: () => void loadSkills(),
                  children: 'Retry',
                }),
              ],
            })
          : jsx('pre', {
              className: 'hw-docs-pre',
              children: skillMd || 'No SKILL.md found.',
            }),
    ],
  })
}
