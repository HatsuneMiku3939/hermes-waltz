import {
  DEFAULT_BRIEF_INSTRUCTIONS,
  DEFAULT_TRIAGE_INSTRUCTIONS,
  DEFAULT_TRIAGE_TIMEOUT_SEC,
  EMPTY_MODEL_OPTIONS,
  MAX_AUTO_ACTIONS,
  MAX_TRIAGE_RULES,
  normalizeTriageContextDetail,
} from './constants.mjs'
import {
  extractHostedConnectorAlias,
  formatExtraParamsWithoutConnectorAlias,
  formatJsonObject,
  normalizeSourceList,
  readSourceConfig,
} from './formatters.mjs'

export function emptyNewConnectorDraft() {
  return {
    name: '',
    tool: '',
    paramsText: '{}',
    items_path: '',
    id_field: 'id',
    title_field: 'title',
    timestamp_field: '',
    snippet_field: '',
  }
}

export function normalizeCustomSourceDrafts(rawList) {
  if (!Array.isArray(rawList)) {
    return []
  }
  return rawList
    .filter((entry) => entry && typeof entry === 'object')
    .map((entry) => ({
      name: typeof entry.name === 'string' ? entry.name : '',
      kind: typeof entry.kind === 'string' && entry.kind.trim() ? entry.kind.trim() : undefined,
      server: typeof entry.server === 'string' && entry.server.trim() ? entry.server.trim() : undefined,
      tool: typeof entry.tool === 'string' ? entry.tool : '',
      paramsText: formatJsonObject(entry.params),
      items_path: typeof entry.items_path === 'string' ? entry.items_path : '',
      id_field: typeof entry.id_field === 'string' && entry.id_field.trim() ? entry.id_field : 'id',
      title_field:
        typeof entry.title_field === 'string' && entry.title_field.trim()
          ? entry.title_field
          : 'title',
      timestamp_field: typeof entry.timestamp_field === 'string' ? entry.timestamp_field : '',
      snippet_field: typeof entry.snippet_field === 'string' ? entry.snippet_field : '',
      thread_field: typeof entry.thread_field === 'string' ? entry.thread_field : '',
      participants_field:
        typeof entry.participants_field === 'string' ? entry.participants_field : '',
      due_field: typeof entry.due_field === 'string' ? entry.due_field : '',
      status_field: typeof entry.status_field === 'string' ? entry.status_field : '',
      lifecycle_map:
        entry.lifecycle_map && typeof entry.lifecycle_map === 'object' && !Array.isArray(entry.lifecycle_map)
          ? { ...entry.lifecycle_map }
          : undefined,
    }))
}

export function normalizeRuleDrafts(rawList, maxItems, idPrefix) {
  if (!Array.isArray(rawList)) {
    return []
  }
  return rawList
    .filter((entry) => entry && typeof entry === 'object')
    .slice(0, maxItems)
    .map((entry, idx) => ({
      id: typeof entry.id === 'string' && entry.id.trim() ? entry.id.trim() : `${idPrefix}-${idx + 1}`,
      title: typeof entry.title === 'string' ? entry.title : '',
      enabled: typeof entry.enabled === 'boolean' ? entry.enabled : true,
      sources: normalizeSourceList(Array.isArray(entry.sources) ? entry.sources : []),
      instruction: typeof entry.instruction === 'string' ? entry.instruction : '',
    }))
}

export function normalizeAutoActionDrafts(rawList) {
  return normalizeRuleDrafts(rawList, MAX_AUTO_ACTIONS, 'aa')
}

export function createEmptyAutoActionDraft() {
  const rand = Math.random().toString(36).slice(2, 6)
  return {
    id: `aa-${Date.now().toString(36)}-${rand}`,
    title: '',
    enabled: true,
    sources: [],
    instruction: '',
  }
}

export function normalizeTriageRuleDrafts(rawList) {
  return normalizeRuleDrafts(rawList, MAX_TRIAGE_RULES, 'tr')
}

export function createEmptyTriageRuleDraft() {
  const rand = Math.random().toString(36).slice(2, 6)
  return {
    id: `tr-${Date.now().toString(36)}-${rand}`,
    title: '',
    enabled: true,
    sources: [],
    instruction: '',
  }
}

export function initialDraft(route) {
  const settings = route && typeof route.settings === 'object' && route.settings ? route.settings : {}
  const quiet = settings.quiet_hours && typeof settings.quiet_hours === 'object' ? settings.quiet_hours : {}
  const gmailCfg = readSourceConfig(settings, 'gmail')
  const gcalCfg = readSourceConfig(settings, 'googlecalendar')
  const gtCfg = readSourceConfig(settings, 'googletasks')
  const linearCfg = readSourceConfig(settings, 'linear')
  const notionCfg = readSourceConfig(settings, 'notion')

  return {
    sources: normalizeSourceList(route.sources),
    pollInterval:
      route.poll_interval_sec !== undefined && route.poll_interval_sec !== null
        ? String(route.poll_interval_sec)
        : '600',
    dailyBriefEnabled:
      typeof settings.daily_brief_enabled === 'boolean' ? settings.daily_brief_enabled : true,
    dailyBriefTime: route.daily_brief_time || '',
    briefInstructions:
      typeof settings.brief_instructions === 'string'
        ? settings.brief_instructions
        : DEFAULT_BRIEF_INSTRUCTIONS,
    timezone: route.timezone || 'UTC',
    gmailQuery: typeof gmailCfg.query === 'string' ? gmailCfg.query : 'in:inbox is:unread',
    gmailMaxResults:
      gmailCfg.max_results !== undefined && gmailCfg.max_results !== null
        ? String(gmailCfg.max_results)
        : '',
    gmailTrackVanished:
      typeof gmailCfg.track_vanished === 'boolean' ? gmailCfg.track_vanished : false,
    gmailMaxRefetchPerPoll:
      gmailCfg.max_refetch_per_poll !== undefined && gmailCfg.max_refetch_per_poll !== null
        ? String(gmailCfg.max_refetch_per_poll)
        : '10',
    gmailConnectorAlias: extractHostedConnectorAlias(gmailCfg),
    gmailConnectorAliasPinned: Boolean(extractHostedConnectorAlias(gmailCfg)),
    gmailExtraParams: formatExtraParamsWithoutConnectorAlias(gmailCfg.extra_params),
    gcalCalendarId:
      typeof gcalCfg.calendar_id === 'string' && gcalCfg.calendar_id.trim()
        ? gcalCfg.calendar_id
        : 'primary',
    gcalLookaheadHours:
      gcalCfg.lookahead_hours !== undefined && gcalCfg.lookahead_hours !== null
        ? String(gcalCfg.lookahead_hours)
        : '24',
    gcalMaxResults:
      gcalCfg.max_results !== undefined && gcalCfg.max_results !== null
        ? String(gcalCfg.max_results)
        : '20',
    gcalSingleEvents:
      typeof gcalCfg.single_events === 'boolean' ? gcalCfg.single_events : true,
    gcalOrderBy:
      'order_by' in gcalCfg
        ? (typeof gcalCfg.order_by === 'string' ? gcalCfg.order_by : '')
        : 'startTime',
    gcalTrackVanished:
      typeof gcalCfg.track_vanished === 'boolean' ? gcalCfg.track_vanished : true,
    gcalMaxRefetchPerPoll:
      gcalCfg.max_refetch_per_poll !== undefined && gcalCfg.max_refetch_per_poll !== null
        ? String(gcalCfg.max_refetch_per_poll)
        : '10',
    gcalConnectorAlias: extractHostedConnectorAlias(gcalCfg),
    gcalConnectorAliasPinned: Boolean(extractHostedConnectorAlias(gcalCfg)),
    gcalExtraParams: formatExtraParamsWithoutConnectorAlias(gcalCfg.extra_params),
    gtShowCompleted:
      typeof gtCfg.show_completed === 'boolean' ? gtCfg.show_completed : false,
    gtShowAssigned:
      typeof gtCfg.show_assigned === 'boolean' ? gtCfg.show_assigned : false,
    gtDueLookaheadDays:
      gtCfg.due_lookahead_days !== undefined && gtCfg.due_lookahead_days !== null
        ? String(gtCfg.due_lookahead_days)
        : '',
    gtTasklistFilter: Array.isArray(gtCfg.tasklist_filter)
      ? gtCfg.tasklist_filter.join('\n')
      : '',
    gtMaxResults:
      gtCfg.max_results !== undefined && gtCfg.max_results !== null
        ? String(gtCfg.max_results)
        : '50',
    gtTrackVanished:
      typeof gtCfg.track_vanished === 'boolean' ? gtCfg.track_vanished : true,
    gtMaxRefetchPerPoll:
      gtCfg.max_refetch_per_poll !== undefined && gtCfg.max_refetch_per_poll !== null
        ? String(gtCfg.max_refetch_per_poll)
        : '10',
    gtConnectorAlias: extractHostedConnectorAlias(gtCfg),
    gtConnectorAliasPinned: Boolean(extractHostedConnectorAlias(gtCfg)),
    gtExtraParams: formatExtraParamsWithoutConnectorAlias(gtCfg.extra_params),
    linearAssigneeId:
      typeof linearCfg.assignee_id === 'string' ? linearCfg.assignee_id : 'me',
    linearProjectId:
      typeof linearCfg.project_id === 'string' ? linearCfg.project_id : '',
    linearExcludeCompleted:
      typeof linearCfg.exclude_completed === 'boolean' ? linearCfg.exclude_completed : true,
    linearMaxResults:
      linearCfg.max_results !== undefined && linearCfg.max_results !== null
        ? String(linearCfg.max_results)
        : '50',
    linearTrackVanished:
      typeof linearCfg.track_vanished === 'boolean' ? linearCfg.track_vanished : true,
    linearMaxRefetchPerPoll:
      linearCfg.max_refetch_per_poll !== undefined && linearCfg.max_refetch_per_poll !== null
        ? String(linearCfg.max_refetch_per_poll)
        : '10',
    linearConnectorAlias: extractHostedConnectorAlias(linearCfg),
    linearConnectorAliasPinned: Boolean(extractHostedConnectorAlias(linearCfg)),
    linearExtraParams: formatExtraParamsWithoutConnectorAlias(linearCfg.extra_params),
    notionDatabaseIds: Array.isArray(notionCfg.database_ids)
      ? notionCfg.database_ids.join('\n')
      : '',
    notionSortTimestamp:
      notionCfg.sort_timestamp === 'created_time' ? 'created_time' : 'last_edited_time',
    notionTitleProperty:
      typeof notionCfg.title_property === 'string' ? notionCfg.title_property : '',
    notionStatusProperty:
      typeof notionCfg.status_property === 'string' ? notionCfg.status_property : '',
    notionDueProperty:
      typeof notionCfg.due_property === 'string' ? notionCfg.due_property : '',
    notionLifecycleMap: formatJsonObject(notionCfg.lifecycle_map),
    notionFilter:
      notionCfg.filter && typeof notionCfg.filter === 'object'
        ? formatJsonObject(notionCfg.filter)
        : '',
    notionMaxResults:
      notionCfg.max_results !== undefined && notionCfg.max_results !== null
        ? String(notionCfg.max_results)
        : '25',
    notionTrackVanished:
      typeof notionCfg.track_vanished === 'boolean' ? notionCfg.track_vanished : false,
    notionMaxRefetchPerPoll:
      notionCfg.max_refetch_per_poll !== undefined && notionCfg.max_refetch_per_poll !== null
        ? String(notionCfg.max_refetch_per_poll)
        : '10',
    notionConnectorAlias: extractHostedConnectorAlias(notionCfg),
    notionConnectorAliasPinned: Boolean(extractHostedConnectorAlias(notionCfg)),
    notionExtraParams: formatExtraParamsWithoutConnectorAlias(notionCfg.extra_params),
    customSources: normalizeCustomSourceDrafts(settings.custom_sources),
    quietEnabled: Boolean(quiet.enabled),
    quietStart: typeof quiet.start === 'string' && quiet.start ? quiet.start : '23:00',
    quietEnd: typeof quiet.end === 'string' && quiet.end ? quiet.end : '07:00',
    triageEnabled: typeof settings.triage_enabled === 'boolean' ? settings.triage_enabled : true,
    triageMode: settings.triage_mode === 'full' ? 'full' : 'light',
    triageContextDetail: normalizeTriageContextDetail(settings.triage_context_detail),
    triageTimeoutSec:
      typeof settings.triage_timeout_sec === 'number' &&
      Number.isInteger(settings.triage_timeout_sec)
        ? String(settings.triage_timeout_sec)
        : String(DEFAULT_TRIAGE_TIMEOUT_SEC),
    triageModel: typeof settings.triage_model === 'string' ? settings.triage_model : '',
    triageProvider: typeof settings.triage_provider === 'string' ? settings.triage_provider : '',
    workspaceDir: typeof settings.workspace_dir === 'string' ? settings.workspace_dir : '',
    triageInstructions:
      typeof settings.triage_instructions === 'string'
        ? settings.triage_instructions
        : DEFAULT_TRIAGE_INSTRUCTIONS,
    triageRules: normalizeTriageRuleDrafts(settings.triage_rules),
    autoActions: normalizeAutoActionDrafts(settings.auto_actions),
  }
}

export function normalizeModelOptions(raw) {
  if (!raw || typeof raw !== 'object') {
    return EMPTY_MODEL_OPTIONS
  }

  const defaultProvider = typeof raw.provider === 'string' ? raw.provider.trim() : ''
  const defaultModel = typeof raw.model === 'string' ? raw.model.trim() : ''
  const rawProviders = Array.isArray(raw.providers) ? raw.providers : []
  const seenSlugs = new Set()
  const registeredProviders = []

  for (const item of rawProviders) {
    if (!item || typeof item !== 'object') continue
    const isUsable =
      item.authenticated === true || item.is_current === true || item.is_user_defined === true
    if (!isUsable) continue

    const slug = typeof item.slug === 'string' ? item.slug.trim() : ''
    if (!slug || seenSlugs.has(slug)) continue
    seenSlugs.add(slug)

    const name = typeof item.name === 'string' ? item.name.trim() : ''
    const unavailable = new Set(
      Array.isArray(item.unavailable_models)
        ? item.unavailable_models
            .filter((modelId) => typeof modelId === 'string')
            .map((modelId) => modelId.trim())
            .filter(Boolean)
        : []
    )
    const seenModels = new Set()
    const models = []
    if (Array.isArray(item.models)) {
      for (const candidate of item.models) {
        if (typeof candidate !== 'string') continue
        const modelId = candidate.trim()
        if (!modelId || unavailable.has(modelId) || seenModels.has(modelId)) continue
        seenModels.add(modelId)
        models.push(modelId)
      }
    }

    registeredProviders.push({
      slug,
      name: name || slug,
      models,
      isCurrent: item.is_current === true,
    })
  }

  // Keep the current active provider first while preserving Hermes catalog order.
  registeredProviders.sort((a, b) => (a.isCurrent === b.isCurrent ? 0 : a.isCurrent ? -1 : 1))

  return {
    defaultProvider,
    defaultModel,
    registeredProviders,
  }
}
