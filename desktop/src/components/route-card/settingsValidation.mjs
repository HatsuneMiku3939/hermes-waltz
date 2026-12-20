import {
  MAX_AUTO_ACTION_INSTRUCTION,
  MAX_AUTO_ACTION_TITLE,
  MAX_AUTO_ACTIONS,
  MAX_INSTRUCTIONS,
  MAX_TRIAGE_MODEL,
  MAX_TRIAGE_PROVIDER,
  MAX_TRIAGE_RULE_INSTRUCTION,
  MAX_TRIAGE_RULE_TITLE,
  MAX_TRIAGE_RULES,
  MAX_TRIAGE_TIMEOUT_SEC,
  MAX_WORKSPACE_DIR,
  MIN_TRIAGE_TIMEOUT_SEC,
} from '../../constants.mjs'
import { formatJsonObject, parseJsonObject } from '../../formatters.mjs'
import { validateRuleList } from './ruleHelpers.mjs'

function validateBoundedInt(rawValue, { allowEmpty, min, max, errorText }) {
  const text = String(rawValue ?? '').trim()
  if (text === '') {
    if (allowEmpty) {
      return { ok: true, present: false, value: null }
    }
    return { ok: false, error: errorText }
  }
  const parsed = Number(rawValue)
  if (!Number.isInteger(parsed) || parsed < min || parsed > max) {
    return { ok: false, error: errorText }
  }
  return { ok: true, present: true, value: parsed }
}

export function validateGmailSourceConfig(draft) {
  const gmailCfg = {
    query: draft.gmailQuery.trim() || 'in:inbox is:unread',
  }
  const maxRes = validateBoundedInt(draft.gmailMaxResults, {
    allowEmpty: true,
    min: 1,
    max: 100,
    errorText: 'Gmail max_results must be an integer between 1 and 100.',
  })
  if (!maxRes.ok) {
    return maxRes
  }
  if (maxRes.present) {
    gmailCfg.max_results = maxRes.value
  }

  const maxRefetch = validateBoundedInt(draft.gmailMaxRefetchPerPoll, {
    allowEmpty: false,
    min: 1,
    max: 50,
    errorText: 'Gmail max_refetch_per_poll must be an integer between 1 and 50.',
  })
  if (!maxRefetch.ok) {
    return maxRefetch
  }
  gmailCfg.track_vanished = Boolean(draft.gmailTrackVanished)
  gmailCfg.max_refetch_per_poll = maxRefetch.value

  const parsedExtra = parseJsonObject(draft.gmailExtraParams, 'Gmail extra_params')
  if (!parsedExtra.ok) {
    return { ok: false, error: parsedExtra.error }
  }
  gmailCfg.extra_params = parsedExtra.value
  return { ok: true, value: gmailCfg }
}

export function validateGoogleCalendarSourceConfig(draft) {
  const calId = draft.gcalCalendarId.trim() || 'primary'
  const lookahead = validateBoundedInt(draft.gcalLookaheadHours, {
    allowEmpty: false,
    min: 1,
    max: 720,
    errorText: 'Google Calendar lookahead_hours must be an integer between 1 and 720.',
  })
  if (!lookahead.ok) {
    return lookahead
  }

  const maxRes = validateBoundedInt(draft.gcalMaxResults, {
    allowEmpty: false,
    min: 1,
    max: 100,
    errorText: 'Google Calendar max_results must be an integer between 1 and 100.',
  })
  if (!maxRes.ok) {
    return maxRes
  }

  const maxRefetch = validateBoundedInt(draft.gcalMaxRefetchPerPoll, {
    allowEmpty: false,
    min: 1,
    max: 50,
    errorText: 'Google Calendar max_refetch_per_poll must be an integer between 1 and 50.',
  })
  if (!maxRefetch.ok) {
    return maxRefetch
  }

  const parsedExtra = parseJsonObject(draft.gcalExtraParams, 'Google Calendar extra_params')
  if (!parsedExtra.ok) {
    return { ok: false, error: parsedExtra.error }
  }

  return {
    ok: true,
    value: {
      calendar_id: calId,
      lookahead_hours: lookahead.value,
      max_results: maxRes.value,
      single_events: Boolean(draft.gcalSingleEvents),
      order_by: draft.gcalOrderBy.trim() || null,
      track_vanished: Boolean(draft.gcalTrackVanished),
      max_refetch_per_poll: maxRefetch.value,
      extra_params: parsedExtra.value,
    },
  }
}

export function validateCustomSources(customSources) {
  const validated = []
  const seenNames = new Set()
  for (let idx = 0; idx < customSources.length; idx += 1) {
    const entry = customSources[idx]
    const name = (entry.name || '').trim()
    if (!name) {
      return {
        ok: false,
        error: `Custom connector ${idx + 1} requires a non-empty name.`,
      }
    }
    const lowerName = name.toLowerCase()
    if (seenNames.has(lowerName)) {
      return {
        ok: false,
        error: `Duplicate custom connector name: "${name}".`,
      }
    }
    seenNames.add(lowerName)

    const tool = (entry.tool || '').trim()
    if (!tool) {
      return {
        ok: false,
        error: `Custom connector "${name}" requires a non-empty tool name.`,
      }
    }

    const parsedParams = parseJsonObject(entry.paramsText, `Connector source "${name}" params`)
    if (!parsedParams.ok) {
      return { ok: false, error: parsedParams.error }
    }

    validated.push({
      name,
      tool,
      params: parsedParams.value,
      items_path: (entry.items_path || '').trim(),
      id_field: (entry.id_field || '').trim() || 'id',
      title_field: (entry.title_field || '').trim() || 'title',
      timestamp_field: (entry.timestamp_field || '').trim(),
      snippet_field: (entry.snippet_field || '').trim(),
    })
  }
  return { ok: true, value: validated }
}

export function validateNewConnectorDraft(newConnector, existingCustomSources) {
  const name = newConnector.name.trim()
  if (!name) {
    return { ok: false, error: 'Custom connector name is required.' }
  }
  const tool = newConnector.tool.trim()
  if (!tool) {
    return { ok: false, error: 'Connector tool name is required.' }
  }
  const duplicate = existingCustomSources.some(
    (entry) => entry.name.trim().toLowerCase() === name.toLowerCase()
  )
  if (duplicate) {
    return {
      ok: false,
      error: `A custom connector named "${name}" already exists.`,
    }
  }
  const parsedParams = parseJsonObject(newConnector.paramsText, 'Connector params')
  if (!parsedParams.ok) {
    return { ok: false, error: parsedParams.error }
  }

  return {
    ok: true,
    value: {
      name,
      tool,
      paramsText: formatJsonObject(parsedParams.value),
      items_path: newConnector.items_path.trim(),
      id_field: newConnector.id_field.trim() || 'id',
      title_field: newConnector.title_field.trim() || 'title',
      timestamp_field: newConnector.timestamp_field.trim(),
      snippet_field: newConnector.snippet_field.trim(),
    },
  }
}

export function buildRouteSettingsPayload(draft, route, availableSources) {
  const parsedPoll = Number(draft.pollInterval)
  if (!Number.isInteger(parsedPoll) || parsedPoll < 0) {
    return { ok: false, error: 'Poll interval must be a non-negative integer.' }
  }

  const trimmedTz = draft.timezone.trim()
  if (!trimmedTz) {
    return { ok: false, error: 'Timezone is required (IANA format, e.g. Asia/Tokyo or UTC).' }
  }

  const allowedSourceTypes = new Set(
    (availableSources || []).filter((name) => name !== 'connector')
  )
  const existingConfigs = {}
  if (
    route.settings &&
    typeof route.settings.source_configs === 'object' &&
    route.settings.source_configs
  ) {
    for (const [key, value] of Object.entries(route.settings.source_configs)) {
      if (allowedSourceTypes.size === 0 || allowedSourceTypes.has(key)) {
        existingConfigs[key] = value
      }
    }
  }

  if (draft.sources.includes('gmail')) {
    const gmailResult = validateGmailSourceConfig(draft)
    if (!gmailResult.ok) {
      return gmailResult
    }
    existingConfigs.gmail = gmailResult.value
  }

  if (draft.sources.includes('googlecalendar')) {
    const gcalResult = validateGoogleCalendarSourceConfig(draft)
    if (!gcalResult.ok) {
      return gcalResult
    }
    existingConfigs.googlecalendar = gcalResult.value
  }

  const customSourcesResult = validateCustomSources(draft.customSources)
  if (!customSourcesResult.ok) {
    return customSourcesResult
  }

  if (draft.briefInstructions.length > MAX_INSTRUCTIONS) {
    return {
      ok: false,
      error: `Brief instructions must be at most ${MAX_INSTRUCTIONS} characters.`,
    }
  }

  if (draft.triageInstructions.length > MAX_INSTRUCTIONS) {
    return {
      ok: false,
      error: `Triage instructions must be at most ${MAX_INSTRUCTIONS} characters.`,
    }
  }

  const triageRulesResult = validateRuleList(draft.triageRules, {
    pluralLabel: 'Triage Rules',
    singularLabel: 'Triage Rule',
    maxCount: MAX_TRIAGE_RULES,
    maxTitleLength: MAX_TRIAGE_RULE_TITLE,
    maxInstructionLength: MAX_TRIAGE_RULE_INSTRUCTION,
  })
  if (!triageRulesResult.ok) {
    return triageRulesResult
  }

  const autoActionsResult = validateRuleList(draft.autoActions, {
    pluralLabel: 'Auto-Actions',
    singularLabel: 'Auto-Action',
    maxCount: MAX_AUTO_ACTIONS,
    maxTitleLength: MAX_AUTO_ACTION_TITLE,
    maxInstructionLength: MAX_AUTO_ACTION_INSTRUCTION,
  })
  if (!autoActionsResult.ok) {
    return autoActionsResult
  }

  const trimmedWorkspace = draft.workspaceDir.trim()
  if (trimmedWorkspace.length > MAX_WORKSPACE_DIR) {
    return {
      ok: false,
      error: `Workspace directory must be at most ${MAX_WORKSPACE_DIR} characters.`,
    }
  }

  const rawTriageTimeout = String(draft.triageTimeoutSec ?? '').trim()
  const parsedTriageTimeout = rawTriageTimeout ? Number(rawTriageTimeout) : NaN
  if (
    !Number.isInteger(parsedTriageTimeout) ||
    parsedTriageTimeout < MIN_TRIAGE_TIMEOUT_SEC ||
    parsedTriageTimeout > MAX_TRIAGE_TIMEOUT_SEC
  ) {
    return {
      ok: false,
      error: `Triage timeout must be an integer between ${MIN_TRIAGE_TIMEOUT_SEC} and ${MAX_TRIAGE_TIMEOUT_SEC} seconds.`,
    }
  }

  const trimmedTriageModel = String(draft.triageModel ?? '').trim()
  if (trimmedTriageModel.length > MAX_TRIAGE_MODEL) {
    return {
      ok: false,
      error: `Triage model must be at most ${MAX_TRIAGE_MODEL} characters.`,
    }
  }
  if (trimmedTriageModel.startsWith('-')) {
    return { ok: false, error: 'Triage model must not start with "-".' }
  }

  const trimmedTriageProvider = String(draft.triageProvider ?? '').trim()
  if (trimmedTriageProvider.length > MAX_TRIAGE_PROVIDER) {
    return {
      ok: false,
      error: `Triage provider must be at most ${MAX_TRIAGE_PROVIDER} characters.`,
    }
  }
  if (trimmedTriageProvider.startsWith('-')) {
    return { ok: false, error: 'Triage provider must not start with "-".' }
  }

  return {
    ok: true,
    body: {
      sources: draft.sources,
      poll_interval_sec: parsedPoll,
      daily_brief_enabled: draft.dailyBriefEnabled,
      daily_brief_time: draft.dailyBriefTime.trim() ? draft.dailyBriefTime.trim() : null,
      brief_instructions: draft.briefInstructions,
      timezone: trimmedTz,
      source_configs: existingConfigs,
      custom_sources: customSourcesResult.value,
      quiet_hours: {
        enabled: draft.quietEnabled,
        start: draft.quietStart.trim() || '23:00',
        end: draft.quietEnd.trim() || '07:00',
      },
      triage_enabled: draft.triageEnabled,
      triage_mode: draft.triageMode,
      triage_timeout_sec: parsedTriageTimeout,
      triage_model: trimmedTriageModel,
      triage_provider: trimmedTriageProvider,
      workspace_dir: trimmedWorkspace,
      triage_instructions: draft.triageInstructions,
      triage_rules: triageRulesResult.value,
      auto_actions: autoActionsResult.value,
    },
  }
}
