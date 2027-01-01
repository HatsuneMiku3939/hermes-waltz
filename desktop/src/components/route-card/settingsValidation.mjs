import {
  DEFAULT_TRIAGE_CONTEXT_DETAIL,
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
  TRIAGE_CONTEXT_DETAIL_OPTIONS,
  normalizeTriageContextDetail,
} from '../../constants.mjs'
import {
  extractHostedConnectorAlias,
  formatJsonObject,
  parseJsonObject,
} from '../../formatters.mjs'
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

function validateCommonSourceFields(
  draft,
  {
    label,
    maxResultsKey,
    trackVanishedKey,
    maxRefetchKey,
    connectorAliasKey,
    extraParamsKey,
    allowEmptyMaxResults = false,
  }
) {
  const maxRes = validateBoundedInt(draft[maxResultsKey], {
    allowEmpty: allowEmptyMaxResults,
    min: 1,
    max: 100,
    errorText: `${label} max_results must be an integer between 1 and 100.`,
  })
  if (!maxRes.ok) {
    return maxRes
  }

  const maxRefetch = validateBoundedInt(draft[maxRefetchKey], {
    allowEmpty: false,
    min: 1,
    max: 50,
    errorText: `${label} max_refetch_per_poll must be an integer between 1 and 50.`,
  })
  if (!maxRefetch.ok) {
    return maxRefetch
  }

  const parsedExtra = parseJsonObject(draft[extraParamsKey], `${label} extra_params`)
  if (!parsedExtra.ok) {
    return { ok: false, error: parsedExtra.error }
  }
  if (Object.prototype.hasOwnProperty.call(parsedExtra.value, 'connector_alias')) {
    return {
      ok: false,
      error: `${label} extra_params cannot contain "connector_alias". Use the dedicated connector_alias field instead.`,
    }
  }

  const common = {
    track_vanished: Boolean(draft[trackVanishedKey]),
    max_refetch_per_poll: maxRefetch.value,
    extra_params: parsedExtra.value,
  }
  if (maxRes.present) {
    common.max_results = maxRes.value
  }
  if (connectorAliasKey) {
    const alias = String(draft[connectorAliasKey] ?? '').trim()
    if (alias) {
      common.connector_alias = alias
    }
  }
  return { ok: true, value: common }
}

export function validateGmailSourceConfig(draft) {
  const common = validateCommonSourceFields(draft, {
    label: 'Gmail',
    maxResultsKey: 'gmailMaxResults',
    trackVanishedKey: 'gmailTrackVanished',
    maxRefetchKey: 'gmailMaxRefetchPerPoll',
    connectorAliasKey: 'gmailConnectorAlias',
    extraParamsKey: 'gmailExtraParams',
    allowEmptyMaxResults: true,
  })
  if (!common.ok) {
    return common
  }
  return {
    ok: true,
    value: {
      query: draft.gmailQuery.trim() || 'in:inbox is:unread',
      ...common.value,
    },
  }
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

  const common = validateCommonSourceFields(draft, {
    label: 'Google Calendar',
    maxResultsKey: 'gcalMaxResults',
    trackVanishedKey: 'gcalTrackVanished',
    maxRefetchKey: 'gcalMaxRefetchPerPoll',
    connectorAliasKey: 'gcalConnectorAlias',
    extraParamsKey: 'gcalExtraParams',
  })
  if (!common.ok) {
    return common
  }

  return {
    ok: true,
    value: {
      calendar_id: calId,
      lookahead_hours: lookahead.value,
      single_events: Boolean(draft.gcalSingleEvents),
      order_by: draft.gcalOrderBy.trim() || null,
      ...common.value,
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

    const payloadEntry = {
      name,
      tool,
      params: parsedParams.value,
      items_path: (entry.items_path || '').trim(),
      id_field: (entry.id_field || '').trim() || 'id',
      title_field: (entry.title_field || '').trim() || 'title',
      timestamp_field: (entry.timestamp_field || '').trim(),
      snippet_field: (entry.snippet_field || '').trim(),
    }
    if (typeof entry.kind === 'string' && entry.kind.trim()) {
      payloadEntry.kind = entry.kind.trim()
    }
    if (typeof entry.server === 'string' && entry.server.trim()) {
      payloadEntry.server = entry.server.trim()
    }
    for (const passthroughField of ['thread_field', 'participants_field', 'due_field', 'status_field']) {
      if (typeof entry[passthroughField] === 'string' && entry[passthroughField].trim()) {
        payloadEntry[passthroughField] = entry[passthroughField].trim()
      }
    }
    if (entry.lifecycle_map && typeof entry.lifecycle_map === 'object' && !Array.isArray(entry.lifecycle_map)) {
      payloadEntry.lifecycle_map = { ...entry.lifecycle_map }
    }
    validated.push(payloadEntry)
  }
  return { ok: true, value: validated }
}

export function validateGoogleTasksSourceConfig(draft) {
  const dueDays = validateBoundedInt(draft.gtDueLookaheadDays, {
    allowEmpty: true,
    min: 1,
    max: 365,
    errorText: 'Google Tasks due_lookahead_days must be an integer between 1 and 365.',
  })
  if (!dueDays.ok) {
    return dueDays
  }

  const common = validateCommonSourceFields(draft, {
    label: 'Google Tasks',
    maxResultsKey: 'gtMaxResults',
    trackVanishedKey: 'gtTrackVanished',
    maxRefetchKey: 'gtMaxRefetchPerPoll',
    connectorAliasKey: 'gtConnectorAlias',
    extraParamsKey: 'gtExtraParams',
  })
  if (!common.ok) {
    return common
  }

  const tasklistFilter = String(draft.gtTasklistFilter ?? '')
    .split(/[\n,]/)
    .map((entry) => entry.trim())
    .filter(Boolean)
  if (tasklistFilter.length > 50) {
    return { ok: false, error: 'Google Tasks tasklist_filter cannot exceed 50 entries.' }
  }

  return {
    ok: true,
    value: {
      show_completed: Boolean(draft.gtShowCompleted),
      show_assigned: Boolean(draft.gtShowAssigned),
      due_lookahead_days: dueDays.present ? dueDays.value : null,
      tasklist_filter: tasklistFilter,
      ...common.value,
    },
  }
}

export function validateLinearSourceConfig(draft) {
  const assigneeId = String(draft.linearAssigneeId ?? '').trim()
  if (assigneeId.length > 128) {
    return { ok: false, error: 'Linear assignee_id must be at most 128 characters.' }
  }
  const projectId = String(draft.linearProjectId ?? '').trim()
  if (projectId.length > 128) {
    return { ok: false, error: 'Linear project_id must be at most 128 characters.' }
  }

  const common = validateCommonSourceFields(draft, {
    label: 'Linear',
    maxResultsKey: 'linearMaxResults',
    trackVanishedKey: 'linearTrackVanished',
    maxRefetchKey: 'linearMaxRefetchPerPoll',
    connectorAliasKey: 'linearConnectorAlias',
    extraParamsKey: 'linearExtraParams',
  })
  if (!common.ok) {
    return common
  }

  return {
    ok: true,
    value: {
      assignee_id: assigneeId,
      project_id: projectId,
      exclude_completed: Boolean(draft.linearExcludeCompleted),
      ...common.value,
    },
  }
}

const VALID_LIFECYCLES = new Map([
  ['active', 'active'],
  ['completed', 'completed'],
  ['cancelled', 'cancelled'],
  ['canceled', 'cancelled'],
  ['archived', 'archived'],
  ['deleted', 'deleted'],
])

function validateLifecycleMap(rawText, label) {
  const parsed = parseJsonObject(rawText ?? '{}', label)
  if (!parsed.ok) {
    return { ok: false, error: parsed.error }
  }
  const entries = Object.entries(parsed.value)
  if (entries.length > 50) {
    return { ok: false, error: `${label} cannot exceed 50 entries.` }
  }
  const normalized = {}
  for (const [rawKey, rawVal] of entries) {
    const strippedKey = String(rawKey).trim()
    if (!strippedKey || strippedKey.length > 64) {
      return {
        ok: false,
        error: `${label} keys must be non-empty strings (at most 64 characters).`,
      }
    }
    const lowerKey = strippedKey.toLowerCase()
    if (Object.prototype.hasOwnProperty.call(normalized, lowerKey)) {
      return {
        ok: false,
        error: `Duplicate case-insensitive key "${strippedKey}" in ${label}.`,
      }
    }
    const normVal =
      typeof rawVal === 'string' ? VALID_LIFECYCLES.get(rawVal.trim().toLowerCase()) : undefined
    if (!normVal) {
      return {
        ok: false,
        error: `Invalid lifecycle "${String(rawVal)}" for "${strippedKey}" in ${label}.`,
      }
    }
    normalized[lowerKey] = normVal
  }
  return { ok: true, value: normalized }
}

export function validateNotionSourceConfig(draft) {
  const databaseIds = String(draft.notionDatabaseIds ?? '')
    .split(/[\n,]/)
    .map((entry) => entry.trim())
    .filter(Boolean)
  if (databaseIds.length === 0) {
    return {
      ok: false,
      error: 'Notion database_ids requires at least one database UUID or Notion URL.',
    }
  }
  if (databaseIds.length > 10) {
    return { ok: false, error: 'Notion database_ids cannot exceed 10 entries.' }
  }

  const sortTimestamp =
    draft.notionSortTimestamp === 'created_time' ? 'created_time' : 'last_edited_time'
  const titleProp = String(draft.notionTitleProperty ?? '').trim()
  const statusProp = String(draft.notionStatusProperty ?? '').trim()
  const dueProp = String(draft.notionDueProperty ?? '').trim()
  if (titleProp.length > 128 || statusProp.length > 128 || dueProp.length > 128) {
    return { ok: false, error: 'Notion property names must be at most 128 characters.' }
  }

  let filterValue = null
  const rawFilter = String(draft.notionFilter ?? '').trim()
  if (rawFilter) {
    const parsedFilter = parseJsonObject(rawFilter, 'Notion filter')
    if (!parsedFilter.ok) {
      return { ok: false, error: parsedFilter.error }
    }
    filterValue = parsedFilter.value
  }

  const lifecycleMapResult = validateLifecycleMap(
    draft.notionLifecycleMap,
    'Notion lifecycle_map'
  )
  if (!lifecycleMapResult.ok) {
    return lifecycleMapResult
  }

  const common = validateCommonSourceFields(draft, {
    label: 'Notion',
    maxResultsKey: 'notionMaxResults',
    trackVanishedKey: 'notionTrackVanished',
    maxRefetchKey: 'notionMaxRefetchPerPoll',
    connectorAliasKey: 'notionConnectorAlias',
    extraParamsKey: 'notionExtraParams',
  })
  if (!common.ok) {
    return common
  }

  return {
    ok: true,
    value: {
      database_ids: databaseIds,
      filter: filterValue,
      sort_timestamp: sortTimestamp,
      title_property: titleProp,
      status_property: statusProp,
      due_property: dueProp,
      lifecycle_map: lifecycleMapResult.value,
      ...common.value,
    },
  }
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

const HOSTED_SOURCE_VALIDATORS = {
  gmail: validateGmailSourceConfig,
  googlecalendar: validateGoogleCalendarSourceConfig,
  googletasks: validateGoogleTasksSourceConfig,
  linear: validateLinearSourceConfig,
  notion: validateNotionSourceConfig,
}

export const HOSTED_CONNECTOR_SOURCES = Object.keys(HOSTED_SOURCE_VALIDATORS)

function assembleSourceConfigs(draft, route, availableSources) {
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

  for (const [hostedSource, validateSource] of Object.entries(HOSTED_SOURCE_VALIDATORS)) {
    if (!draft.sources.includes(hostedSource)) {
      continue
    }
    const sourceResult = validateSource(draft)
    if (!sourceResult.ok) {
      return sourceResult
    }
    existingConfigs[hostedSource] = sourceResult.value
  }

  const savedConfigs =
    route.settings &&
    typeof route.settings.source_configs === 'object' &&
    route.settings.source_configs
      ? route.settings.source_configs
      : {}
  for (const hostedSource of HOSTED_CONNECTOR_SOURCES) {
    const prevAlias = extractHostedConnectorAlias(savedConfigs[hostedSource])
    if (!prevAlias) {
      continue
    }
    if (draft.sources.includes(hostedSource)) {
      const nextAlias = extractHostedConnectorAlias(existingConfigs[hostedSource])
      if (nextAlias !== prevAlias) {
        return {
          ok: false,
          error: `${hostedSource}: use a new route to change or remove connector_alias.`,
        }
      }
    } else if (!existingConfigs[hostedSource]) {
      existingConfigs[hostedSource] = { ...savedConfigs[hostedSource] }
    }
  }

  return { ok: true, value: existingConfigs }
}

function validateTriageAndActionSettings(draft) {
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

  const triageTimeoutResult = validateBoundedInt(draft.triageTimeoutSec, {
    allowEmpty: false,
    min: MIN_TRIAGE_TIMEOUT_SEC,
    max: MAX_TRIAGE_TIMEOUT_SEC,
    errorText: `Triage timeout must be an integer between ${MIN_TRIAGE_TIMEOUT_SEC} and ${MAX_TRIAGE_TIMEOUT_SEC} seconds.`,
  })
  if (!triageTimeoutResult.ok) {
    return triageTimeoutResult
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

  const rawContextDetail =
    draft.triageContextDetail === undefined || draft.triageContextDetail === null
      ? DEFAULT_TRIAGE_CONTEXT_DETAIL
      : normalizeTriageContextDetail(draft.triageContextDetail, '')
  if (!rawContextDetail) {
    return {
      ok: false,
      error: `Triage context detail must be one of: ${TRIAGE_CONTEXT_DETAIL_OPTIONS.join(', ')}.`,
    }
  }

  return {
    ok: true,
    value: {
      triage_context_detail: rawContextDetail,
      triage_timeout_sec: triageTimeoutResult.value,
      triage_model: trimmedTriageModel,
      triage_provider: trimmedTriageProvider,
      workspace_dir: trimmedWorkspace,
      triage_rules: triageRulesResult.value,
      auto_actions: autoActionsResult.value,
    },
  }
}

export function buildRouteSettingsPayload(draft, route, availableSources) {
  const pollResult = validateBoundedInt(draft.pollInterval, {
    allowEmpty: false,
    min: 0,
    max: Number.MAX_SAFE_INTEGER,
    errorText: 'Poll interval must be a non-negative integer.',
  })
  if (!pollResult.ok) {
    return pollResult
  }

  const trimmedTz = draft.timezone.trim()
  if (!trimmedTz) {
    return { ok: false, error: 'Timezone is required (IANA format, e.g. Asia/Tokyo or UTC).' }
  }

  const sourceConfigsResult = assembleSourceConfigs(draft, route, availableSources)
  if (!sourceConfigsResult.ok) {
    return sourceConfigsResult
  }

  const customSourcesResult = validateCustomSources(draft.customSources)
  if (!customSourcesResult.ok) {
    return customSourcesResult
  }

  const triageSettingsResult = validateTriageAndActionSettings(draft)
  if (!triageSettingsResult.ok) {
    return triageSettingsResult
  }

  return {
    ok: true,
    body: {
      sources: draft.sources,
      poll_interval_sec: pollResult.value,
      daily_brief_enabled: draft.dailyBriefEnabled,
      daily_brief_time: draft.dailyBriefTime.trim() ? draft.dailyBriefTime.trim() : null,
      brief_instructions: draft.briefInstructions,
      timezone: trimmedTz,
      source_configs: sourceConfigsResult.value,
      custom_sources: customSourcesResult.value,
      quiet_hours: {
        enabled: draft.quietEnabled,
        start: draft.quietStart.trim() || '23:00',
        end: draft.quietEnd.trim() || '07:00',
      },
      triage_enabled: draft.triageEnabled,
      triage_mode: draft.triageMode,
      triage_instructions: draft.triageInstructions,
      ...triageSettingsResult.value,
    },
  }
}
