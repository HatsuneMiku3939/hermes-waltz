import { normalizeSourceList } from '../../formatters.mjs'

export function appendRuleDraft(list, maxCount, createEmpty) {
  if (list.length >= maxCount) {
    return list
  }
  return [...list, createEmpty()]
}

export function patchRuleDraft(list, index, patch) {
  return list.map((item, idx) => (idx === index ? Object.assign({}, item, patch) : item))
}

export function toggleRuleDraftSource(list, index, sourceName, checked) {
  return list.map((item, idx) => {
    if (idx !== index) {
      return item
    }
    const current = Array.isArray(item.sources) ? item.sources : []
    const nextSources = checked
      ? normalizeSourceList([...current, sourceName])
      : current.filter((src) => src !== sourceName)
    return Object.assign({}, item, { sources: nextSources })
  })
}

export function removeRuleDraft(list, index) {
  return list.filter((_, idx) => idx !== index)
}

export function validateRuleList(
  rules,
  { pluralLabel, singularLabel, maxCount, maxTitleLength, maxInstructionLength }
) {
  if (rules.length > maxCount) {
    return {
      ok: false,
      error: `${pluralLabel} must contain at most ${maxCount} rules.`,
    }
  }

  const validated = []
  for (let idx = 0; idx < rules.length; idx += 1) {
    const entry = rules[idx]
    const title = (entry.title || '').trim()
    if (!title) {
      return {
        ok: false,
        error: `${singularLabel} ${idx + 1} requires a non-empty title.`,
      }
    }
    if (title.length > maxTitleLength) {
      return {
        ok: false,
        error: `${singularLabel} "${title.slice(0, 32)}" title must be at most ${maxTitleLength} characters.`,
      }
    }
    const instruction = (entry.instruction || '').trim()
    if (!instruction) {
      return {
        ok: false,
        error: `${singularLabel} "${title}" requires a non-empty instruction.`,
      }
    }
    if (instruction.length > maxInstructionLength) {
      return {
        ok: false,
        error: `${singularLabel} "${title}" instruction must be at most ${maxInstructionLength} characters.`,
      }
    }
    const cleaned = {
      title,
      enabled: Boolean(entry.enabled),
      sources: normalizeSourceList(Array.isArray(entry.sources) ? entry.sources : []),
      instruction,
    }
    const trimmedId = (entry.id || '').trim()
    if (trimmedId) {
      cleaned.id = trimmedId
    }
    validated.push(cleaned)
  }

  return { ok: true, value: validated }
}

export function formatRuleListSummary(rules, fallbackPrefix) {
  const total = rules.length
  const activeRules = rules.filter((item) => item.enabled !== false)
  const activeCount = activeRules.length
  if (total === 0) {
    return { total, activeCount, summary: '0 configured' }
  }
  const pool = activeCount > 0 ? activeRules : rules
  const titles = pool.map((item, idx) => (item.title || '').trim() || `${fallbackPrefix}-${idx + 1}`)
  const top3 = titles.slice(0, 3).join(', ')
  const rest = titles.length - 3
  const titlesLabel = rest > 0 ? `${top3} +${rest}` : top3
  const countLabel =
    activeCount === total ? `${activeCount} active` : `${activeCount}/${total} active`
  return { total, activeCount, summary: `${countLabel} · ${titlesLabel}` }
}
