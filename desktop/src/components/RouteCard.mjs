import { Badge, Button, Checkbox, Input, Switch, Textarea } from '@hermes/plugin-sdk'
import { useCallback, useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import {
  DEFAULT_BRIEF_INSTRUCTIONS,
  DEFAULT_TRIAGE_INSTRUCTIONS,
  DEFAULT_TRIAGE_TIMEOUT_SEC,
  EMPTY_MODEL_OPTIONS,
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
  RUNS_PAGE_SIZE,
} from '../constants.mjs'
import {
  createEmptyAutoActionDraft,
  createEmptyTriageRuleDraft,
  emptyNewConnectorDraft,
  initialDraft,
} from '../drafts.mjs'
import {
  decisionVariant,
  errorMessage,
  formatJsonObject,
  formatPollInterval,
  formatSourceError,
  formatSummaryWindow,
  formatTimeUntil,
  formatTimestamp,
  normalizeSourceList,
  parseJsonObject,
  summarizeDeliveryHealth,
} from '../formatters.mjs'
import { CollapsibleSection } from './CollapsibleSection.mjs'
import { RunInspectorPanel } from './RunInspectorPanel.mjs'

export function RouteCard({ ctx, entry, availableSources, modelOptions, onRefresh, refreshNonce }) {
  const route = entry.route || {}
  const routeId = route.route_id || ''
  const activeTimers = Array.isArray(entry.active_timers) ? entry.active_timers : []
  const initialRuns = Array.isArray(entry.recent_runs) ? entry.recent_runs : []
  const initialTotalRuns =
    typeof entry.total_runs === 'number' ? entry.total_runs : initialRuns.length
  const routeSourceErrors = Array.isArray(entry.source_errors) ? entry.source_errors : []
  const trackedCount = Number(entry.tracked_events_count || 0)
  const pendingManualWake = Boolean(route.pending_manual_wake)
  const deliveryHealth =
    entry.delivery_health && typeof entry.delivery_health === 'object'
      ? entry.delivery_health
      : null
  const deliveryWarning = summarizeDeliveryHealth(deliveryHealth, routeId)
  const summaryStats =
    entry.summary_stats && typeof entry.summary_stats === 'object' ? entry.summary_stats : null
  const stats24h = summaryStats && summaryStats['24h'] ? summaryStats['24h'] : null
  const stats7d = summaryStats && summaryStats['7d'] ? summaryStats['7d'] : null
  const pendingOutboxCount = Number(
    (stats24h && stats24h.pending_outbox) ||
      (stats7d && stats7d.pending_outbox) ||
      entry.pending_outbox_count ||
      0
  )

  const syncKey = JSON.stringify({
    routeId,
    updatedAt: route.updated_at,
    sources: route.sources,
    poll: route.poll_interval_sec,
    brief: route.daily_brief_time,
    tz: route.timezone,
    settings: route.settings,
  })

  const [draft, setDraft] = useState(() => initialDraft(route))
  const [newConnector, setNewConnector] = useState(() => emptyNewConnectorDraft())
  const [connectorFeedback, setConnectorFeedback] = useState(null)
  const [saving, setSaving] = useState(false)
  const [saveFeedback, setSaveFeedback] = useState(null)
  const [waking, setWaking] = useState(false)
  const [wakeFeedback, setWakeFeedback] = useState(null)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [copiedRebindPrompt, setCopiedRebindPrompt] = useState(false)

  const handleCopyRebindPrompt = async () => {
    if (!deliveryWarning) {
      return
    }
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(deliveryWarning.prompt)
        setCopiedRebindPrompt(true)
        setTimeout(() => setCopiedRebindPrompt(false), 2500)
      }
    } catch {
      setCopiedRebindPrompt(false)
    }
  }

  const [followupTitle, setFollowupTitle] = useState('')
  const [followupDelay, setFollowupDelay] = useState('1h')
  const [addingTimer, setAddingTimer] = useState(false)
  const [cancellingTimerId, setCancellingTimerId] = useState(null)
  const [timerFeedback, setTimerFeedback] = useState(null)

  const [runsPage, setRunsPage] = useState(initialRuns)
  const [runsTotal, setRunsTotal] = useState(initialTotalRuns)
  const [runsOffset, setRunsOffset] = useState(0)
  const [runsLoading, setRunsLoading] = useState(false)
  const [runsError, setRunsError] = useState(null)

  const [expandedRunId, setExpandedRunId] = useState(null)
  const [runDetails, setRunDetails] = useState({})
  const [loadingRunId, setLoadingRunId] = useState(null)
  const [runDetailErrors, setRunDetailErrors] = useState({})

  const [sectionsOpen, setSectionsOpen] = useState(() => ({
    schedule: false,
    dailyBrief: false,
    triage: false,
    triageRules: false,
    autoActions: false,
    inboxSources: false,
    customConnectors: false,
    timers: activeTimers.length > 0,
    runs: true,
  }))

  const toggleSection = (key) => {
    setSectionsOpen((prev) => Object.assign({}, prev, { [key]: !prev[key] }))
  }

  const allSectionKeys = [
    'schedule',
    'dailyBrief',
    'triage',
    'triageRules',
    'autoActions',
    'inboxSources',
    'customConnectors',
    'timers',
    'runs',
  ]
  const allExpanded = allSectionKeys.every((key) => Boolean(sectionsOpen[key]))
  const handleToggleAllSections = () => {
    const nextOpen = !allExpanded
    setSectionsOpen({
      schedule: nextOpen,
      dailyBrief: nextOpen,
      triage: nextOpen,
      triageRules: nextOpen,
      autoActions: nextOpen,
      inboxSources: nextOpen,
      customConnectors: nextOpen,
      timers: nextOpen,
      runs: nextOpen,
    })
  }

  useEffect(() => {
    setDraft(initialDraft(route))
  }, [syncKey])

  const fetchRunsPage = useCallback(
    async (targetOffset) => {
      if (!routeId) {
        return
      }
      setRunsLoading(true)
      setRunsError(null)
      try {
        const data = await ctx.rest(
          '/routes/' +
            encodeURIComponent(routeId) +
            '/runs?limit=' +
            String(RUNS_PAGE_SIZE) +
            '&offset=' +
            String(targetOffset)
        )
        const items = data && Array.isArray(data.runs) ? data.runs : []
        const total = data && typeof data.total === 'number' ? data.total : items.length
        const nextOffset = data && typeof data.offset === 'number' ? data.offset : targetOffset
        setRunsPage(items)
        setRunsTotal(total)
        setRunsOffset(nextOffset)
      } catch (err) {
        setRunsError(errorMessage(err, 'Failed to load wake runs.'))
      } finally {
        setRunsLoading(false)
      }
    },
    [ctx, routeId]
  )

  useEffect(() => {
    setRunDetails({})
    setRunDetailErrors({})
    setExpandedRunId(null)
    if (refreshNonce <= 1 && runsOffset === 0 && initialTotalRuns <= initialRuns.length) {
      setRunsPage(initialRuns)
      setRunsTotal(initialTotalRuns)
      setRunsError(null)
      return
    }
    void fetchRunsPage(runsOffset)
  }, [refreshNonce])

  const handleChangeRunsPage = (nextOffset) => {
    const safeOffset = Math.max(0, nextOffset)
    setExpandedRunId(null)
    void fetchRunsPage(safeOffset)
  }

  const fetchRunDetail = useCallback(
    async (runId) => {
      setLoadingRunId(runId)
      setRunDetailErrors((prev) => {
        const next = Object.assign({}, prev)
        delete next[runId]
        return next
      })
      try {
        const detail = await ctx.rest(
          '/routes/' + encodeURIComponent(routeId) + '/runs/' + encodeURIComponent(String(runId))
        )
        setRunDetails((prev) => Object.assign({}, prev, { [runId]: detail }))
      } catch (err) {
        setRunDetailErrors((prev) =>
          Object.assign({}, prev, {
            [runId]: errorMessage(err, 'Failed to load run trace.'),
          })
        )
      } finally {
        setLoadingRunId((prev) => (prev === runId ? null : prev))
      }
    },
    [ctx, routeId]
  )

  const handleToggleRun = (runId) => {
    if (expandedRunId === runId) {
      setExpandedRunId(null)
      return
    }
    setExpandedRunId(runId)
    if (!runDetails[runId]) {
      void fetchRunDetail(runId)
    }
  }

  const updateDraft = (patch) => {
    setSaveFeedback(null)
    setDraft((prev) => Object.assign({}, prev, patch))
  }

  const allSourceOptions = normalizeSourceList([
    'googlecalendar',
    'gmail',
    ...(availableSources || []),
    ...(route.sources || []),
    ...draft.sources,
  ]).filter((name) => name !== 'connector')

  const updateCustomSource = (index, patch) => {
    setSaveFeedback(null)
    setConnectorFeedback(null)
    setDraft((prev) => {
      const nextList = prev.customSources.map((item, idx) =>
        idx === index ? Object.assign({}, item, patch) : item
      )
      return Object.assign({}, prev, { customSources: nextList })
    })
  }

  const removeCustomSource = (index) => {
    setSaveFeedback(null)
    setConnectorFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, {
        customSources: prev.customSources.filter((_, idx) => idx !== index),
      })
    )
  }

  const addTriageRule = () => {
    setSaveFeedback(null)
    setDraft((prev) => {
      if (prev.triageRules.length >= MAX_TRIAGE_RULES) {
        return prev
      }
      return Object.assign({}, prev, {
        triageRules: [...prev.triageRules, createEmptyTriageRuleDraft()],
      })
    })
  }

  const updateTriageRule = (index, patch) => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const nextList = prev.triageRules.map((item, idx) =>
        idx === index ? Object.assign({}, item, patch) : item
      )
      return Object.assign({}, prev, { triageRules: nextList })
    })
  }

  const toggleTriageRuleSource = (index, sourceName, checked) => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const nextList = prev.triageRules.map((item, idx) => {
        if (idx !== index) {
          return item
        }
        const current = Array.isArray(item.sources) ? item.sources : []
        const nextSources = checked
          ? normalizeSourceList([...current, sourceName])
          : current.filter((src) => src !== sourceName)
        return Object.assign({}, item, { sources: nextSources })
      })
      return Object.assign({}, prev, { triageRules: nextList })
    })
  }

  const removeTriageRule = (index) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, {
        triageRules: prev.triageRules.filter((_, idx) => idx !== index),
      })
    )
  }

  const addAutoAction = () => {
    setSaveFeedback(null)
    setDraft((prev) => {
      if (prev.autoActions.length >= MAX_AUTO_ACTIONS) {
        return prev
      }
      return Object.assign({}, prev, {
        autoActions: [...prev.autoActions, createEmptyAutoActionDraft()],
      })
    })
  }

  const updateAutoAction = (index, patch) => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const nextList = prev.autoActions.map((item, idx) =>
        idx === index ? Object.assign({}, item, patch) : item
      )
      return Object.assign({}, prev, { autoActions: nextList })
    })
  }

  const toggleAutoActionSource = (index, sourceName, checked) => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const nextList = prev.autoActions.map((item, idx) => {
        if (idx !== index) {
          return item
        }
        const current = Array.isArray(item.sources) ? item.sources : []
        const nextSources = checked
          ? normalizeSourceList([...current, sourceName])
          : current.filter((src) => src !== sourceName)
        return Object.assign({}, item, { sources: nextSources })
      })
      return Object.assign({}, prev, { autoActions: nextList })
    })
  }

  const removeAutoAction = (index) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, {
        autoActions: prev.autoActions.filter((_, idx) => idx !== index),
      })
    )
  }

  const handleAddConnectorSource = () => {
    setConnectorFeedback(null)
    setSaveFeedback(null)

    const name = newConnector.name.trim()
    if (!name) {
      setConnectorFeedback({ kind: 'error', text: 'Custom connector name is required.' })
      return
    }
    const tool = newConnector.tool.trim()
    if (!tool) {
      setConnectorFeedback({ kind: 'error', text: 'Connector tool name is required.' })
      return
    }
    const duplicate = draft.customSources.some(
      (entry) => entry.name.trim().toLowerCase() === name.toLowerCase()
    )
    if (duplicate) {
      setConnectorFeedback({
        kind: 'error',
        text: `A custom connector named "${name}" already exists.`,
      })
      return
    }
    const parsedParams = parseJsonObject(newConnector.paramsText, 'Connector params')
    if (!parsedParams.ok) {
      setConnectorFeedback({ kind: 'error', text: parsedParams.error })
      return
    }

    const entry = {
      name,
      tool,
      paramsText: formatJsonObject(parsedParams.value),
      items_path: newConnector.items_path.trim(),
      id_field: newConnector.id_field.trim() || 'id',
      title_field: newConnector.title_field.trim() || 'title',
      timestamp_field: newConnector.timestamp_field.trim(),
      snippet_field: newConnector.snippet_field.trim(),
    }

    setDraft((prev) =>
      Object.assign({}, prev, {
        customSources: [...prev.customSources, entry],
      })
    )
    setNewConnector(emptyNewConnectorDraft())
    setConnectorFeedback({
      kind: 'ok',
      text: `Added "${name}" to draft. Click Save Settings to apply.`,
    })
  }

  const toggleSource = (sourceName, checked) => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const has = prev.sources.includes(sourceName)
      const nextChecked = typeof checked === 'boolean' ? checked : !has
      const nextSources = nextChecked
        ? (has ? prev.sources : [...prev.sources, sourceName])
        : prev.sources.filter((item) => item !== sourceName)
      return Object.assign({}, prev, { sources: nextSources })
    })
  }

  const handleWakeNow = async () => {
    setWaking(true)
    setWakeFeedback(null)
    try {
      await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/wake', {
        method: 'POST',
      })
      setWakeFeedback({ kind: 'ok', text: 'Queued for next tick' })
      await onRefresh()
    } catch (err) {
      setWakeFeedback({
        kind: 'error',
        text: errorMessage(err, 'Failed to queue manual wake.'),
      })
    } finally {
      setWaking(false)
    }
  }

  const handleSaveSettings = async (event) => {
    if (event && typeof event.preventDefault === 'function') {
      event.preventDefault()
    }
    setSaveFeedback(null)

    const parsedPoll = Number(draft.pollInterval)
    if (!Number.isInteger(parsedPoll) || parsedPoll < 0) {
      setSaveFeedback({
        kind: 'error',
        text: 'Poll interval must be a non-negative integer.',
      })
      return
    }

    const trimmedTz = draft.timezone.trim()
    if (!trimmedTz) {
      setSaveFeedback({
        kind: 'error',
        text: 'Timezone is required (IANA format, e.g. Asia/Tokyo or UTC).',
      })
      return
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
      const gmailCfg = {
        query: draft.gmailQuery.trim() || 'in:inbox is:unread',
      }
      if (draft.gmailMaxResults.trim() !== '') {
        const maxRes = Number(draft.gmailMaxResults)
        if (!Number.isInteger(maxRes) || maxRes < 1 || maxRes > 100) {
          setSaveFeedback({
            kind: 'error',
            text: 'Gmail max_results must be an integer between 1 and 100.',
          })
          return
        }
        gmailCfg.max_results = maxRes
      }
      const gmailMaxRefetch = Number(draft.gmailMaxRefetchPerPoll)
      if (
        draft.gmailMaxRefetchPerPoll.trim() === '' ||
        !Number.isInteger(gmailMaxRefetch) ||
        gmailMaxRefetch < 1 ||
        gmailMaxRefetch > 50
      ) {
        setSaveFeedback({
          kind: 'error',
          text: 'Gmail max_refetch_per_poll must be an integer between 1 and 50.',
        })
        return
      }
      gmailCfg.track_vanished = Boolean(draft.gmailTrackVanished)
      gmailCfg.max_refetch_per_poll = gmailMaxRefetch
      const parsedGmailExtra = parseJsonObject(draft.gmailExtraParams, 'Gmail extra_params')
      if (!parsedGmailExtra.ok) {
        setSaveFeedback({ kind: 'error', text: parsedGmailExtra.error })
        return
      }
      gmailCfg.extra_params = parsedGmailExtra.value
      existingConfigs.gmail = gmailCfg
    }

    if (draft.sources.includes('googlecalendar')) {
      const calId = draft.gcalCalendarId.trim() || 'primary'
      const lookahead = Number(draft.gcalLookaheadHours)
      if (!Number.isInteger(lookahead) || lookahead < 1 || lookahead > 720) {
        setSaveFeedback({
          kind: 'error',
          text: 'Google Calendar lookahead_hours must be an integer between 1 and 720.',
        })
        return
      }
      const maxRes = Number(draft.gcalMaxResults)
      if (!Number.isInteger(maxRes) || maxRes < 1 || maxRes > 100) {
        setSaveFeedback({
          kind: 'error',
          text: 'Google Calendar max_results must be an integer between 1 and 100.',
        })
        return
      }
      const gcalMaxRefetch = Number(draft.gcalMaxRefetchPerPoll)
      if (
        draft.gcalMaxRefetchPerPoll.trim() === '' ||
        !Number.isInteger(gcalMaxRefetch) ||
        gcalMaxRefetch < 1 ||
        gcalMaxRefetch > 50
      ) {
        setSaveFeedback({
          kind: 'error',
          text: 'Google Calendar max_refetch_per_poll must be an integer between 1 and 50.',
        })
        return
      }
      const parsedGcalExtra = parseJsonObject(draft.gcalExtraParams, 'Google Calendar extra_params')
      if (!parsedGcalExtra.ok) {
        setSaveFeedback({ kind: 'error', text: parsedGcalExtra.error })
        return
      }
      existingConfigs.googlecalendar = {
        calendar_id: calId,
        lookahead_hours: lookahead,
        max_results: maxRes,
        single_events: Boolean(draft.gcalSingleEvents),
        order_by: draft.gcalOrderBy.trim() || null,
        track_vanished: Boolean(draft.gcalTrackVanished),
        max_refetch_per_poll: gcalMaxRefetch,
        extra_params: parsedGcalExtra.value,
      }
    }

    const validatedCustomSources = []
    const seenConnectorNames = new Set()
    for (let idx = 0; idx < draft.customSources.length; idx += 1) {
      const entry = draft.customSources[idx]
      const name = (entry.name || '').trim()
      if (!name) {
        setSaveFeedback({
          kind: 'error',
          text: `Custom connector ${idx + 1} requires a non-empty name.`,
        })
        return
      }
      const lowerName = name.toLowerCase()
      if (seenConnectorNames.has(lowerName)) {
        setSaveFeedback({
          kind: 'error',
          text: `Duplicate custom connector name: "${name}".`,
        })
        return
      }
      seenConnectorNames.add(lowerName)

      const tool = (entry.tool || '').trim()
      if (!tool) {
        setSaveFeedback({
          kind: 'error',
          text: `Custom connector "${name}" requires a non-empty tool name.`,
        })
        return
      }

      const parsedParams = parseJsonObject(entry.paramsText, `Connector source "${name}" params`)
      if (!parsedParams.ok) {
        setSaveFeedback({ kind: 'error', text: parsedParams.error })
        return
      }

      validatedCustomSources.push({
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

    if (draft.briefInstructions.length > MAX_INSTRUCTIONS) {
      setSaveFeedback({
        kind: 'error',
        text: `Brief instructions must be at most ${MAX_INSTRUCTIONS} characters.`,
      })
      return
    }

    if (draft.triageInstructions.length > MAX_INSTRUCTIONS) {
      setSaveFeedback({
        kind: 'error',
        text: `Triage instructions must be at most ${MAX_INSTRUCTIONS} characters.`,
      })
      return
    }

    if (draft.triageRules.length > MAX_TRIAGE_RULES) {
      setSaveFeedback({
        kind: 'error',
        text: `Triage Rules must contain at most ${MAX_TRIAGE_RULES} rules.`,
      })
      return
    }

    const validatedTriageRules = []
    for (let idx = 0; idx < draft.triageRules.length; idx += 1) {
      const entry = draft.triageRules[idx]
      const title = (entry.title || '').trim()
      if (!title) {
        setSaveFeedback({
          kind: 'error',
          text: `Triage Rule ${idx + 1} requires a non-empty title.`,
        })
        return
      }
      if (title.length > MAX_TRIAGE_RULE_TITLE) {
        setSaveFeedback({
          kind: 'error',
          text: `Triage Rule "${title.slice(0, 32)}" title must be at most ${MAX_TRIAGE_RULE_TITLE} characters.`,
        })
        return
      }
      const instruction = (entry.instruction || '').trim()
      if (!instruction) {
        setSaveFeedback({
          kind: 'error',
          text: `Triage Rule "${title}" requires a non-empty instruction.`,
        })
        return
      }
      if (instruction.length > MAX_TRIAGE_RULE_INSTRUCTION) {
        setSaveFeedback({
          kind: 'error',
          text: `Triage Rule "${title}" instruction must be at most ${MAX_TRIAGE_RULE_INSTRUCTION} characters.`,
        })
        return
      }
      const cleanedRule = {
        title,
        enabled: Boolean(entry.enabled),
        sources: normalizeSourceList(Array.isArray(entry.sources) ? entry.sources : []),
        instruction,
      }
      const trimmedId = (entry.id || '').trim()
      if (trimmedId) {
        cleanedRule.id = trimmedId
      }
      validatedTriageRules.push(cleanedRule)
    }

    if (draft.autoActions.length > MAX_AUTO_ACTIONS) {
      setSaveFeedback({
        kind: 'error',
        text: `Auto-Actions must contain at most ${MAX_AUTO_ACTIONS} rules.`,
      })
      return
    }

    const validatedAutoActions = []
    for (let idx = 0; idx < draft.autoActions.length; idx += 1) {
      const entry = draft.autoActions[idx]
      const title = (entry.title || '').trim()
      if (!title) {
        setSaveFeedback({
          kind: 'error',
          text: `Auto-Action ${idx + 1} requires a non-empty title.`,
        })
        return
      }
      if (title.length > MAX_AUTO_ACTION_TITLE) {
        setSaveFeedback({
          kind: 'error',
          text: `Auto-Action "${title.slice(0, 32)}" title must be at most ${MAX_AUTO_ACTION_TITLE} characters.`,
        })
        return
      }
      const instruction = (entry.instruction || '').trim()
      if (!instruction) {
        setSaveFeedback({
          kind: 'error',
          text: `Auto-Action "${title}" requires a non-empty instruction.`,
        })
        return
      }
      if (instruction.length > MAX_AUTO_ACTION_INSTRUCTION) {
        setSaveFeedback({
          kind: 'error',
          text: `Auto-Action "${title}" instruction must be at most ${MAX_AUTO_ACTION_INSTRUCTION} characters.`,
        })
        return
      }
      const cleanedAction = {
        title,
        enabled: Boolean(entry.enabled),
        sources: normalizeSourceList(Array.isArray(entry.sources) ? entry.sources : []),
        instruction,
      }
      const trimmedId = (entry.id || '').trim()
      if (trimmedId) {
        cleanedAction.id = trimmedId
      }
      validatedAutoActions.push(cleanedAction)
    }

    const trimmedWorkspace = draft.workspaceDir.trim()
    if (trimmedWorkspace.length > MAX_WORKSPACE_DIR) {
      setSaveFeedback({
        kind: 'error',
        text: `Workspace directory must be at most ${MAX_WORKSPACE_DIR} characters.`,
      })
      return
    }

    const rawTriageTimeout = String(draft.triageTimeoutSec ?? '').trim()
    const parsedTriageTimeout = rawTriageTimeout ? Number(rawTriageTimeout) : NaN
    if (
      !Number.isInteger(parsedTriageTimeout) ||
      parsedTriageTimeout < MIN_TRIAGE_TIMEOUT_SEC ||
      parsedTriageTimeout > MAX_TRIAGE_TIMEOUT_SEC
    ) {
      setSaveFeedback({
        kind: 'error',
        text: `Triage timeout must be an integer between ${MIN_TRIAGE_TIMEOUT_SEC} and ${MAX_TRIAGE_TIMEOUT_SEC} seconds.`,
      })
      return
    }

    const trimmedTriageModel = String(draft.triageModel ?? '').trim()
    if (trimmedTriageModel.length > MAX_TRIAGE_MODEL) {
      setSaveFeedback({
        kind: 'error',
        text: `Triage model must be at most ${MAX_TRIAGE_MODEL} characters.`,
      })
      return
    }
    if (trimmedTriageModel.startsWith('-')) {
      setSaveFeedback({
        kind: 'error',
        text: 'Triage model must not start with "-".',
      })
      return
    }

    const trimmedTriageProvider = String(draft.triageProvider ?? '').trim()
    if (trimmedTriageProvider.length > MAX_TRIAGE_PROVIDER) {
      setSaveFeedback({
        kind: 'error',
        text: `Triage provider must be at most ${MAX_TRIAGE_PROVIDER} characters.`,
      })
      return
    }
    if (trimmedTriageProvider.startsWith('-')) {
      setSaveFeedback({
        kind: 'error',
        text: 'Triage provider must not start with "-".',
      })
      return
    }

    const body = {
      sources: draft.sources,
      poll_interval_sec: parsedPoll,
      daily_brief_enabled: draft.dailyBriefEnabled,
      daily_brief_time: draft.dailyBriefTime.trim() ? draft.dailyBriefTime.trim() : null,
      brief_instructions: draft.briefInstructions,
      timezone: trimmedTz,
      source_configs: existingConfigs,
      custom_sources: validatedCustomSources,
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
      triage_rules: validatedTriageRules,
      auto_actions: validatedAutoActions,
    }

    setSaving(true)
    try {
      await ctx.rest('/routes/' + encodeURIComponent(routeId), {
        method: 'PUT',
        body,
      })
      setSaveFeedback({ kind: 'ok', text: 'Settings saved.' })
      await onRefresh()
    } catch (err) {
      setSaveFeedback({
        kind: 'error',
        text: errorMessage(err, 'Failed to save route settings.'),
      })
    } finally {
      setSaving(false)
    }
  }

  const handleDeleteRoute = async () => {
    setDeleting(true)
    setSaveFeedback(null)
    try {
      await ctx.rest('/routes/' + encodeURIComponent(routeId), {
        method: 'DELETE',
      })
      await onRefresh()
    } catch (err) {
      setSaveFeedback({
        kind: 'error',
        text: errorMessage(err, 'Failed to delete route.'),
      })
      setDeleting(false)
      setConfirmingDelete(false)
    }
  }

  const handleAddTimer = async (event) => {
    event.preventDefault()
    setTimerFeedback(null)

    const title = followupTitle.trim()
    if (!title) {
      setTimerFeedback({ kind: 'error', text: 'Enter a follow-up title.' })
      return
    }
    const delay = followupDelay.trim()
    if (!delay) {
      setTimerFeedback({ kind: 'error', text: 'Enter a delay such as 1h30m, 45m, or 2d.' })
      return
    }

    setAddingTimer(true)
    try {
      await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/timers', {
        method: 'POST',
        body: {
          title,
          delay,
        },
      })
      setFollowupTitle('')
      setTimerFeedback({ kind: 'ok', text: 'Follow-up scheduled.' })
      await onRefresh()
    } catch (err) {
      setTimerFeedback({
        kind: 'error',
        text: errorMessage(err, 'Failed to schedule follow-up.'),
      })
    } finally {
      setAddingTimer(false)
    }
  }

  const handleCancelTimer = async (timerId) => {
    setTimerFeedback(null)
    setCancellingTimerId(timerId)
    try {
      await ctx.rest(
        '/routes/' + encodeURIComponent(routeId) + '/timers/' + encodeURIComponent(timerId),
        { method: 'DELETE' }
      )
      await onRefresh()
    } catch (err) {
      setTimerFeedback({
        kind: 'error',
        text: errorMessage(err, 'Failed to cancel timer.'),
      })
    } finally {
      setCancellingTimerId(null)
    }
  }

  const gmailEnabled = draft.sources.includes('gmail')
  const gcalEnabled = draft.sources.includes('googlecalendar')
  const isDirty = JSON.stringify(draft) !== JSON.stringify(initialDraft(route))

  const pollNum = Number(draft.pollInterval)
  const pollPart =
    Number.isFinite(pollNum) && pollNum === 0 && String(draft.pollInterval ?? '').trim() !== ''
      ? 'Polling off'
      : `Every ${formatPollInterval(draft.pollInterval)}`
  const tzPart = (draft.timezone || '').trim() || 'UTC'
  const quietPart = draft.quietEnabled
    ? `Quiet ${draft.quietStart || '23:00'}–${draft.quietEnd || '07:00'}`
    : 'Quiet off'
  const scheduleSummary = `${pollPart} · ${tzPart} · ${quietPart}`

  const dailyBriefSummary = draft.dailyBriefEnabled
    ? `ON · ${(draft.dailyBriefTime || '').trim() || 'no time set'}`
    : 'OFF'

  const totalTriageRules = draft.triageRules.length
  const activeTriageRules = draft.triageRules.filter((rule) => rule.enabled !== false)
  const activeTriageRulesCount = activeTriageRules.length
  let triageRulesSummary = '0 configured'
  if (totalTriageRules > 0) {
    const rulePool = activeTriageRulesCount > 0 ? activeTriageRules : draft.triageRules
    const titles = rulePool.map((rule, idx) => (rule.title || '').trim() || `rule-${idx + 1}`)
    const top3 = titles.slice(0, 3).join(', ')
    const rest = titles.length - 3
    const titlesLabel = rest > 0 ? `${top3} +${rest}` : top3
    const countLabel =
      activeTriageRulesCount === totalTriageRules
        ? `${activeTriageRulesCount} active`
        : `${activeTriageRulesCount}/${totalTriageRules} active`
    triageRulesSummary = `${countLabel} · ${titlesLabel}`
  }

  const triageRulesSuffix =
    activeTriageRulesCount > 0
      ? ` · ${activeTriageRulesCount} ${activeTriageRulesCount === 1 ? 'rule' : 'rules'}`
      : ''
  const summaryTriageOverride = [
    String(draft.triageProvider || '').trim(),
    String(draft.triageModel || '').trim(),
  ]
    .filter(Boolean)
    .join('/')
  const triageOverrideSuffix = summaryTriageOverride ? ` · ${summaryTriageOverride}` : ''
  const triageSummary = draft.triageEnabled
    ? `ON · ${draft.triageMode || 'light'} · ${
        String(draft.triageTimeoutSec || '').trim() || DEFAULT_TRIAGE_TIMEOUT_SEC
      }s${triageOverrideSuffix}${triageRulesSuffix}`
    : 'OFF'

  const resolvedModelOptions = modelOptions || EMPTY_MODEL_OPTIONS
  const defaultProvider = resolvedModelOptions.defaultProvider || ''
  const defaultModel = resolvedModelOptions.defaultModel || ''
  const registeredProviders = Array.isArray(resolvedModelOptions.registeredProviders)
    ? resolvedModelOptions.registeredProviders
    : []
  const hasSavedFallbackProvider =
    Boolean(draft.triageProvider) &&
    !registeredProviders.some((provider) => provider.slug === draft.triageProvider)
  const effectiveProviderSlug = draft.triageProvider || defaultProvider
  const effectiveProvider =
    registeredProviders.find((provider) => provider.slug === effectiveProviderSlug) ||
    (!draft.triageProvider ? registeredProviders.find((provider) => provider.isCurrent) : null) ||
    null
  const availableModels = effectiveProvider ? effectiveProvider.models : []
  const hasSavedFallbackModel =
    Boolean(draft.triageModel) && !availableModels.includes(draft.triageModel)
  const triageModelHint = effectiveProvider
    ? availableModels.length > 0
      ? `Models for ${
          effectiveProvider.name && effectiveProvider.name !== effectiveProvider.slug
            ? `${effectiveProvider.name} (${effectiveProvider.slug})`
            : effectiveProvider.slug
        }. Leave on Default to inherit Hermes.`
      : `No catalog models reported for ${effectiveProvider.slug}. Leave on Default to inherit Hermes.`
    : 'Select a provider to browse its models, or leave on Default to inherit Hermes.'

  const totalAutoActions = draft.autoActions.length
  const activeAutoActions = draft.autoActions.filter((action) => action.enabled !== false)
  const activeAutoCount = activeAutoActions.length
  let autoActionsSummary = '0 configured'
  if (totalAutoActions > 0) {
    const actionPool = activeAutoCount > 0 ? activeAutoActions : draft.autoActions
    const titles = actionPool.map(
      (action, idx) => (action.title || '').trim() || `action-${idx + 1}`
    )
    const top3 = titles.slice(0, 3).join(', ')
    const rest = titles.length - 3
    const titlesLabel = rest > 0 ? `${top3} +${rest}` : top3
    const countLabel =
      activeAutoCount === totalAutoActions
        ? `${activeAutoCount} active`
        : `${activeAutoCount}/${totalAutoActions} active`
    autoActionsSummary = `${countLabel} · ${titlesLabel}`
  }

  const totalCustomCount = draft.customSources.length
  const activeCustomList = draft.customSources.filter((src) => src.enabled !== false)
  const activeCustomCount = activeCustomList.length
  let inboxSourcesSummary = 'Timer-only'
  if (draft.sources.length > 0 || activeCustomCount > 0) {
    const sourceParts = []
    if (draft.sources.length > 0) {
      sourceParts.push(draft.sources.join(', '))
    }
    if (totalCustomCount > 0) {
      sourceParts.push(`${totalCustomCount} custom`)
    }
    inboxSourcesSummary = sourceParts.join(' · ')
  }

  let customConnectorsSummary = '0 configured'
  if (totalCustomCount > 0) {
    const sourcePool = activeCustomCount > 0 ? activeCustomList : draft.customSources
    const names = sourcePool.map((src, idx) => (src.name || '').trim() || `connector-${idx + 1}`)
    const top3 = names.slice(0, 3).join(', ')
    const rest = names.length - 3
    const namesLabel = rest > 0 ? `${top3} +${rest}` : top3
    const countLabel =
      activeCustomCount === totalCustomCount
        ? `${activeCustomCount} active`
        : `${activeCustomCount}/${totalCustomCount} active`
    customConnectorsSummary = `${countLabel} · ${namesLabel}`
  }

  let soonestDueAt = null
  let soonestMs = Infinity
  for (const timer of activeTimers) {
    if (!timer || !timer.due_at) {
      continue
    }
    const ms = new Date(timer.due_at).getTime()
    if (Number.isFinite(ms) && ms < soonestMs) {
      soonestMs = ms
      soonestDueAt = timer.due_at
    }
  }
  let timersSummary = '0 active'
  if (activeTimers.length > 0) {
    if (soonestDueAt) {
      const until = formatTimeUntil(soonestDueAt)
      timersSummary = until
        ? `${activeTimers.length} active · next in ${until}`
        : `${activeTimers.length} active · next due now`
    } else {
      timersSummary = `${activeTimers.length} active`
    }
  }

  const latestRun =
    runsOffset === 0 && runsPage.length > 0
      ? runsPage[0]
      : initialRuns.length > 0
        ? initialRuns[0]
        : null
  const lastDecision = latestRun && latestRun.decision ? String(latestRun.decision) : 'none'
  const errorCount =
    routeSourceErrors.length > 0
      ? routeSourceErrors.length
      : latestRun && Array.isArray(latestRun.source_errors)
        ? latestRun.source_errors.length
        : 0
  const runsSummary = `${runsTotal} runs · last ${lastDecision} · ${errorCount} ${
    errorCount === 1 ? 'error' : 'errors'
  }`
  const runsSummaryTone = errorCount > 0 ? 'warn' : 'muted'

  return jsxs('article', {
    className: 'hw-card',
    children: [
      /* Route Header */
      jsxs('header', {
        className: 'hw-card-header',
        children: [
          jsxs('div', {
            className: 'hw-card-header-top',
            children: [
              jsxs('div', {
                className: 'hw-card-title-group',
                children: [
                  jsx('h2', { className: 'hw-route-title', children: routeId }),
                  jsx(Badge, {
                    variant: 'secondary',
                    children: `${trackedCount} tracked ${trackedCount === 1 ? 'event' : 'events'}`,
                  }),
                  activeTimers.length > 0
                    ? jsx(Badge, {
                        variant: 'secondary',
                        children: `${activeTimers.length} active ${
                          activeTimers.length === 1 ? 'timer' : 'timers'
                        }`,
                      })
                    : null,
                  isDirty
                    ? jsx(Badge, {
                        variant: 'outline',
                        children: 'Unsaved',
                      })
                    : null,
                  pendingManualWake
                    ? jsx(Badge, { variant: 'default', children: 'Queued for next tick' })
                    : null,
                  routeSourceErrors.length > 0
                    ? jsx(Badge, {
                        variant: 'destructive',
                        children: `${routeSourceErrors.length} source ${
                          routeSourceErrors.length === 1 ? 'error' : 'errors'
                        }`,
                      })
                    : null,
                  deliveryWarning
                    ? jsx(Badge, {
                        variant: deliveryWarning.badgeVariant,
                        children: deliveryWarning.badgeLabel,
                      })
                    : null,
                ],
              }),
              jsxs('div', {
                className: 'hw-card-actions',
                children: [
                  jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    disabled: waking || deleting,
                    onClick: () => void handleWakeNow(),
                    children: waking ? 'Queuing…' : 'Wake Now',
                  }),
                  jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    disabled: saving || deleting,
                    onClick: () => void handleSaveSettings(),
                    children: saving ? 'Saving…' : isDirty ? 'Save Settings *' : 'Save Settings',
                  }),
                  jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    onClick: handleToggleAllSections,
                    children: allExpanded ? 'Collapse All' : 'Expand All',
                  }),
                  confirmingDelete
                    ? jsxs('div', {
                        className: 'hw-card-actions',
                        children: [
                          jsx(Button, {
                            type: 'button',
                            size: 'sm',
                            variant: 'destructive',
                            disabled: deleting,
                            onClick: () => void handleDeleteRoute(),
                            children: deleting ? 'Deleting…' : 'Confirm Delete',
                          }),
                          jsx(Button, {
                            type: 'button',
                            size: 'sm',
                            variant: 'outline',
                            disabled: deleting,
                            onClick: () => setConfirmingDelete(false),
                            children: 'Cancel',
                          }),
                        ],
                      })
                    : jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        disabled: saving || deleting,
                        onClick: () => setConfirmingDelete(true),
                        children: 'Delete Route',
                      }),
                ],
              }),
            ],
          }),
          (pendingManualWake || wakeFeedback || saveFeedback)
            ? jsxs('div', {
                className: 'hw-status-bar',
                children: [
                  pendingManualWake && (!wakeFeedback || wakeFeedback.kind === 'ok')
                    ? jsx('span', {
                        role: 'status',
                        className: 'hw-wake-queued',
                        children: 'Manual wake queued for next tick.',
                      })
                    : null,
                  wakeFeedback && wakeFeedback.kind === 'error'
                    ? jsx('span', {
                        role: 'alert',
                        className: 'hw-status-err',
                        children: wakeFeedback.text,
                      })
                    : null,
                  saveFeedback
                    ? jsx('span', {
                        role: saveFeedback.kind === 'error' ? 'alert' : 'status',
                        className:
                          saveFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                        children: saveFeedback.text,
                      })
                    : null,
                ],
              })
            : null,
          deliveryWarning
            ? jsxs('div', {
                role: 'alert',
                className: deliveryWarning.awaitingVerification
                  ? 'hw-delivery-banner hw-delivery-banner-verifying'
                  : 'hw-delivery-banner',
                children: [
                  jsxs('div', {
                    className: 'hw-delivery-banner-top',
                    children: [
                      jsx('strong', {
                        className: 'hw-delivery-banner-title',
                        children: deliveryWarning.title,
                      }),
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        onClick: () => void handleCopyRebindPrompt(),
                        children: copiedRebindPrompt ? 'Copied Prompt' : 'Copy Re-bind Prompt',
                      }),
                    ],
                  }),
                  jsx('p', {
                    className: 'hw-delivery-banner-msg',
                    children: deliveryWarning.message,
                  }),
                  deliveryWarning.metaParts.length > 0
                    ? jsx('div', {
                        className: 'hw-delivery-banner-meta',
                        children: deliveryWarning.metaParts.join(' · '),
                      })
                    : null,
                  jsxs('div', {
                    className: 'hw-delivery-banner-hint',
                    children: [
                      jsx('span', {
                        children: 'Open a new target chat and send: ',
                      }),
                      jsx('code', {
                        className: 'hw-mono hw-delivery-prompt',
                        children: deliveryWarning.prompt,
                      }),
                    ],
                  }),
                ],
              })
            : null,
          jsxs('div', {
            className: 'hw-meta-grid',
            children: [
              jsxs('div', {
                className: 'hw-meta-item',
                title: route.session_key || '',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Session:' }),
                  jsx('code', {
                    className: 'hw-mono hw-code-pill',
                    children: route.session_key || '—',
                  }),
                ],
              }),
              jsxs('div', {
                className: 'hw-meta-item',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Seeded:' }),
                  jsx('span', { children: formatTimestamp(route.seeded_at) }),
                ],
              }),
              jsxs('div', {
                className: 'hw-meta-item',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Last daily brief:' }),
                  jsx('span', { children: route.last_daily_brief_date || '—' }),
                ],
              }),
            ],
          }),
          stats24h || stats7d
            ? jsxs('div', {
                className: 'hw-stats-strip',
                children: [
                  stats24h
                    ? jsxs('div', {
                        className: 'hw-stats-window',
                        children: [
                          jsx('span', { className: 'hw-stats-label', children: '24h:' }),
                          jsx('span', {
                            className:
                              Number(stats24h.errors || 0) > 0 ||
                              Number(stats24h.source_error_runs || 0) > 0
                                ? 'hw-stats-warn'
                                : undefined,
                            children: formatSummaryWindow(stats24h),
                          }),
                        ],
                      })
                    : null,
                  stats7d
                    ? jsxs('div', {
                        className: 'hw-stats-window',
                        children: [
                          jsx('span', { className: 'hw-stats-label', children: '7d:' }),
                          jsx('span', {
                            className:
                              Number(stats7d.errors || 0) > 0 ||
                              Number(stats7d.source_error_runs || 0) > 0
                                ? 'hw-stats-warn'
                                : undefined,
                            children: formatSummaryWindow(stats7d),
                          }),
                        ],
                      })
                    : null,
                  pendingOutboxCount > 0
                    ? jsx(Badge, {
                        variant: 'outline',
                        children: `${pendingOutboxCount} pending outbox`,
                      })
                    : null,
                ],
              })
            : null,
        ],
      }),

      /* Card Body */
      jsxs('div', {
        className: 'hw-card-body',
        children: [
          /* Settings Form (Sections 1–4) */
          jsxs('form', {
            onSubmit: handleSaveSettings,
            className: 'hw-settings-form',
            children: [
              /* 1. Schedule & Quiet Hours */
              jsxs(CollapsibleSection, {
                title: 'Schedule & Quiet Hours',
                summary: scheduleSummary,
                open: sectionsOpen.schedule,
                onToggle: () => toggleSection('schedule'),
                children: [
                  jsxs('div', {
                    className: 'hw-field-grid-2',
                    children: [
                      jsxs('label', {
                        className: 'hw-field',
                        children: [
                          jsx('span', {
                            className: 'hw-label',
                            children: 'Poll Interval (seconds)',
                          }),
                          jsx(Input, {
                            type: 'number',
                            min: 0,
                            step: 1,
                            value: draft.pollInterval,
                            onChange: (e) => updateDraft({ pollInterval: e.target.value }),
                            'aria-label': `Poll interval for ${routeId}`,
                          }),
                        ],
                      }),
                      jsxs('label', {
                        className: 'hw-field',
                        children: [
                          jsx('span', { className: 'hw-label', children: 'Timezone (IANA)' }),
                          jsx(Input, {
                            type: 'text',
                            placeholder: 'Asia/Tokyo',
                            value: draft.timezone,
                            onChange: (e) => updateDraft({ timezone: e.target.value }),
                            'aria-label': `Timezone for ${routeId}`,
                          }),
                        ],
                      }),
                    ],
                  }),
                  jsxs('div', {
                    className: 'hw-subsection-divider',
                    children: [
                      jsxs('div', {
                        className: 'hw-switch-row',
                        children: [
                          jsxs('div', {
                            className: 'hw-switch-copy',
                            children: [
                              jsx('span', { className: 'hw-label', children: 'Quiet Hours' }),
                              jsx('span', {
                                className: 'hw-hint',
                                children:
                                  'Suppress ordinary poll alerts during local quiet hours (daily briefs and follow-ups still fire).',
                              }),
                            ],
                          }),
                          jsx(Switch, {
                            checked: draft.quietEnabled,
                            onCheckedChange: (val) => updateDraft({ quietEnabled: Boolean(val) }),
                            'aria-label': `Enable quiet hours for ${routeId}`,
                          }),
                        ],
                      }),
                      draft.quietEnabled
                        ? jsxs('div', {
                            className: 'hw-field-grid-2',
                            children: [
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'Start (HH:MM)' }),
                                  jsx(Input, {
                                    type: 'text',
                                    placeholder: '23:00',
                                    value: draft.quietStart,
                                    onChange: (e) => updateDraft({ quietStart: e.target.value }),
                                  }),
                                ],
                              }),
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'End (HH:MM)' }),
                                  jsx(Input, {
                                    type: 'text',
                                    placeholder: '07:00',
                                    value: draft.quietEnd,
                                    onChange: (e) => updateDraft({ quietEnd: e.target.value }),
                                  }),
                                ],
                              }),
                            ],
                          })
                        : null,
                    ],
                  }),
                ],
              }),

              /* 2. Daily Brief */
              jsxs(CollapsibleSection, {
                title: 'Daily Brief',
                summary: dailyBriefSummary,
                open: sectionsOpen.dailyBrief,
                onToggle: () => toggleSection('dailyBrief'),
                children: [
                  jsxs('div', {
                    className: 'hw-switch-row',
                    children: [
                      jsxs('div', {
                        className: 'hw-switch-copy',
                        children: [
                          jsx('span', { className: 'hw-label', children: 'Enable Daily Brief' }),
                          jsx('span', {
                            className: 'hw-hint',
                            children:
                              'Deliver a scheduled once-per-day briefing in the route timezone.',
                          }),
                        ],
                      }),
                      jsx(Switch, {
                        checked: draft.dailyBriefEnabled,
                        onCheckedChange: (val) =>
                          updateDraft({ dailyBriefEnabled: Boolean(val) }),
                        'aria-label': `Enable daily brief for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'Daily Brief Time (HH:MM)',
                      }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: '08:00',
                        disabled: !draft.dailyBriefEnabled,
                        value: draft.dailyBriefTime,
                        onChange: (e) => updateDraft({ dailyBriefTime: e.target.value }),
                        'aria-label': `Daily brief time for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'Brief Instructions',
                      }),
                      jsx(Textarea, {
                        rows: 3,
                        maxLength: MAX_INSTRUCTIONS,
                        placeholder: DEFAULT_BRIEF_INSTRUCTIONS,
                        value: draft.briefInstructions,
                        onChange: (e) => updateDraft({ briefInstructions: e.target.value }),
                        'aria-label': `Brief instructions for ${routeId}`,
                      }),
                      jsx('span', {
                        className: 'hw-char-count',
                        children: `${draft.briefInstructions.length} / ${MAX_INSTRUCTIONS}`,
                      }),
                    ],
                  }),
                ],
              }),

              /* 3. Triage */
              jsxs(CollapsibleSection, {
                title: 'Triage',
                summary: triageSummary,
                open: sectionsOpen.triage,
                onToggle: () => toggleSection('triage'),
                children: [
                  jsxs('div', {
                    className: 'hw-switch-row',
                    children: [
                      jsxs('div', {
                        className: 'hw-switch-copy',
                        children: [
                          jsx('span', { className: 'hw-label', children: 'Enable Triage' }),
                          jsx('span', {
                            className: 'hw-hint',
                            children:
                              'Run LLM triage on ordinary Inbox changes before interrupting you.',
                          }),
                        ],
                      }),
                      jsx(Switch, {
                        checked: draft.triageEnabled,
                        onCheckedChange: (val) => updateDraft({ triageEnabled: Boolean(val) }),
                        'aria-label': `Enable LLM triage for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'Triage Mode',
                      }),
                      jsxs('select', {
                        className: 'hw-select',
                        value: draft.triageMode,
                        disabled: !draft.triageEnabled,
                        onChange: (e) =>
                          updateDraft({
                            triageMode: e.target.value === 'full' ? 'full' : 'light',
                          }),
                        'aria-label': `Triage mode for ${routeId}`,
                        children: [
                          jsx('option', {
                            value: 'light',
                            children: 'Light (ctx.llm + Hermes memory)',
                          }),
                          jsx('option', {
                            value: 'full',
                            children: 'Full (hermes chat -q harness)',
                          }),
                        ],
                      }),
                      jsx('span', {
                        className: 'hw-hint',
                        children:
                          'Light uses ctx.llm with a compact excerpt of USER.md & MEMORY.md. Full invokes hermes chat -q in read-only mode with full memory, AGENTS.md, and skills.',
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'Triage Timeout (sec)',
                      }),
                      jsx(Input, {
                        type: 'number',
                        min: MIN_TRIAGE_TIMEOUT_SEC,
                        max: MAX_TRIAGE_TIMEOUT_SEC,
                        step: 1,
                        placeholder: String(DEFAULT_TRIAGE_TIMEOUT_SEC),
                        value: draft.triageTimeoutSec,
                        disabled: !draft.triageEnabled,
                        onChange: (e) => updateDraft({ triageTimeoutSec: e.target.value }),
                        'aria-label': `Triage timeout seconds for ${routeId}`,
                      }),
                      jsx('span', {
                        className: 'hw-hint',
                        children: `Maximum time allowed for triage execution (${MIN_TRIAGE_TIMEOUT_SEC}-${MAX_TRIAGE_TIMEOUT_SEC}s, default ${DEFAULT_TRIAGE_TIMEOUT_SEC}s).`,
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
                            children: 'Triage Provider',
                          }),
                          jsxs('select', {
                            className: 'hw-select',
                            value: draft.triageProvider,
                            disabled: !draft.triageEnabled,
                            onChange: (e) => {
                              const nextProvider = e.target.value
                              const nextPatch = { triageProvider: nextProvider }
                              if (draft.triageModel) {
                                const targetSlug = nextProvider || defaultProvider
                                const targetProvider =
                                  registeredProviders.find(
                                    (provider) => provider.slug === targetSlug
                                  ) ||
                                  (!nextProvider
                                    ? registeredProviders.find((provider) => provider.isCurrent)
                                    : null)
                                if (
                                  targetProvider &&
                                  targetProvider.models.length > 0 &&
                                  !targetProvider.models.includes(draft.triageModel)
                                ) {
                                  nextPatch.triageModel = ''
                                }
                              }
                              updateDraft(nextPatch)
                            },
                            'aria-label': `Triage provider for ${routeId}`,
                            children: [
                              jsx(
                                'option',
                                {
                                  value: '',
                                  children: defaultProvider
                                    ? `Default (Hermes: ${defaultProvider})`
                                    : 'Default (inherit Hermes)',
                                },
                                '__default__'
                              ),
                              ...registeredProviders.map((provider) =>
                                jsx(
                                  'option',
                                  {
                                    value: provider.slug,
                                    children:
                                      provider.name && provider.name !== provider.slug
                                        ? `${provider.name} (${provider.slug})`
                                        : provider.slug,
                                  },
                                  provider.slug
                                )
                              ),
                              hasSavedFallbackProvider
                                ? jsx(
                                    'option',
                                    {
                                      value: draft.triageProvider,
                                      children: `Saved: ${draft.triageProvider}`,
                                    },
                                    '__saved__'
                                  )
                                : null,
                            ],
                          }),
                          jsx('span', {
                            className: 'hw-hint',
                            children:
                              'Optional provider override for light and full triage (leave on Default to inherit Hermes).',
                          }),
                        ],
                      }),
                      jsxs('label', {
                        className: 'hw-field',
                        children: [
                          jsx('span', {
                            className: 'hw-label',
                            children: 'Triage Model',
                          }),
                          jsxs('select', {
                            className: 'hw-select',
                            value: draft.triageModel,
                            disabled: !draft.triageEnabled,
                            onChange: (e) => updateDraft({ triageModel: e.target.value }),
                            'aria-label': `Triage model for ${routeId}`,
                            children: [
                              jsx(
                                'option',
                                {
                                  value: '',
                                  children:
                                    defaultModel && !draft.triageProvider
                                      ? `Default (Hermes: ${defaultModel})`
                                      : 'Default (inherit Hermes)',
                                },
                                '__default__'
                              ),
                              ...availableModels.map((modelId) =>
                                jsx(
                                  'option',
                                  {
                                    value: modelId,
                                    children: modelId,
                                  },
                                  modelId
                                )
                              ),
                              hasSavedFallbackModel
                                ? jsx(
                                    'option',
                                    {
                                      value: draft.triageModel,
                                      children: `Saved: ${draft.triageModel}`,
                                    },
                                    '__saved__'
                                  )
                                : null,
                            ],
                          }),
                          jsx('span', {
                            className: 'hw-hint',
                            children: triageModelHint,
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
                        children: 'Workspace Directory',
                      }),
                      jsx(Input, {
                        type: 'text',
                        maxLength: MAX_WORKSPACE_DIR,
                        placeholder: '/path/to/workspace',
                        value: draft.workspaceDir,
                        onChange: (e) => updateDraft({ workspaceDir: e.target.value }),
                        'aria-label': `Workspace directory for ${routeId}`,
                      }),
                      jsx('span', {
                        className: 'hw-hint',
                        children:
                          'Directory passed to full-mode triage (hermes chat --in) so Hermes loads the bound session AGENTS.md and project context.',
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field',
                    children: [
                      jsx('span', {
                        className: 'hw-label',
                        children: 'Triage Instructions',
                      }),
                      jsx(Textarea, {
                        rows: 3,
                        maxLength: MAX_INSTRUCTIONS,
                        placeholder: DEFAULT_TRIAGE_INSTRUCTIONS,
                        value: draft.triageInstructions,
                        onChange: (e) => updateDraft({ triageInstructions: e.target.value }),
                        'aria-label': `Triage instructions for ${routeId}`,
                      }),
                      jsx('span', {
                        className: 'hw-char-count',
                        children: `${draft.triageInstructions.length} / ${MAX_INSTRUCTIONS}`,
                      }),
                    ],
                  }),
                  jsxs(CollapsibleSection, {
                    nested: true,
                    title: 'Triage Rules',
                    summary: triageRulesSummary,
                    open: sectionsOpen.triageRules,
                    onToggle: () => toggleSection('triageRules'),
                    children: [
                      jsx('span', {
                        className: 'hw-hint',
                        children:
                          'Source-scoped triage rules appended to triage context alongside common Triage Instructions when enabled and matching the changed items’ sources (leave Sources empty for all sources). Click Save Settings to persist changes.',
                      }),
                      draft.triageRules.length === 0
                        ? jsx('p', {
                            className: 'hw-hint',
                            children: 'No Triage Rules configured for this route.',
                          })
                        : jsx('div', {
                            className: 'hw-connector-list',
                            children: draft.triageRules.map((rule, idx) =>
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
                                              checked: Boolean(rule.enabled),
                                              onCheckedChange: (val) =>
                                                updateTriageRule(idx, { enabled: Boolean(val) }),
                                              'aria-label': `Enable Triage Rule ${
                                                rule.title || idx + 1
                                              } for ${routeId}`,
                                            }),
                                            jsx('span', { children: 'Enabled' }),
                                          ],
                                        }),
                                        jsx(Button, {
                                          type: 'button',
                                          size: 'sm',
                                          variant: 'outline',
                                          onClick: () => removeTriageRule(idx),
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
                                          maxLength: MAX_TRIAGE_RULE_TITLE,
                                          placeholder: 'Prioritize VIP sender emails',
                                          value: rule.title,
                                          onChange: (e) =>
                                            updateTriageRule(idx, { title: e.target.value }),
                                          'aria-label': `Triage Rule ${idx + 1} title for ${routeId}`,
                                        }),
                                      ],
                                    }),
                                    (() => {
                                      const selectedSources = Array.isArray(rule.sources)
                                        ? rule.sources
                                        : []
                                      const sourceFilterOptions = normalizeSourceList([
                                        ...allSourceOptions,
                                        ...draft.customSources.map((entry) => entry.name),
                                        ...selectedSources,
                                      ])
                                      return jsxs('div', {
                                        className: 'hw-field',
                                        children: [
                                          jsxs('div', {
                                            className: 'hw-field-label-row',
                                            children: [
                                              jsx('span', {
                                                className: 'hw-label',
                                                children: 'Sources',
                                              }),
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
                                                        toggleTriageRuleSource(
                                                          idx,
                                                          sourceName,
                                                          Boolean(val)
                                                        ),
                                                      'aria-label': `Filter Triage Rule ${
                                                        rule.title || idx + 1
                                                      } to source ${sourceName} for ${routeId}`,
                                                    }),
                                                    jsx('span', { children: sourceName }),
                                                  ],
                                                },
                                                `tr-${rule.id || idx}-src-${sourceName}`
                                              )
                                            }),
                                          }),
                                        ],
                                      })
                                    })(),
                                    jsxs('label', {
                                      className: 'hw-field',
                                      children: [
                                        jsx('span', {
                                          className: 'hw-label',
                                          children: 'Instruction',
                                        }),
                                        jsx(Textarea, {
                                          rows: 3,
                                          maxLength: MAX_TRIAGE_RULE_INSTRUCTION,
                                          placeholder:
                                            'Describe when items from the selected sources should interrupt or stay silent.',
                                          value: rule.instruction,
                                          onChange: (e) =>
                                            updateTriageRule(idx, { instruction: e.target.value }),
                                          'aria-label': `Triage Rule ${idx + 1} instruction for ${routeId}`,
                                        }),
                                        jsx('span', {
                                          className: 'hw-char-count',
                                          children: `${rule.instruction.length} / ${MAX_TRIAGE_RULE_INSTRUCTION}`,
                                        }),
                                      ],
                                    }),
                                  ],
                                },
                                rule.id || `triage-rule-${idx}`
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
                            disabled: draft.triageRules.length >= MAX_TRIAGE_RULES,
                            onClick: addTriageRule,
                            children: '+ Add Triage Rule',
                          }),
                          jsx('span', {
                            className: 'hw-hint',
                            children: `${draft.triageRules.length} / ${MAX_TRIAGE_RULES} rules`,
                          }),
                        ],
                      }),
                    ],
                  }),
                ],
              }),

              /* 4. Auto-Actions */
              jsxs(CollapsibleSection, {
                title: 'Auto-Actions',
                summary: autoActionsSummary,
                open: sectionsOpen.autoActions,
                onToggle: () => toggleSection('autoActions'),
                children: [
                  jsx('span', {
                    className: 'hw-hint',
                    children:
                      'Enabled rules are injected when Waltz wakes the bound channel after triage so Hermes can execute matching actions without asking first (still respecting channel approvals and untrusted-excerpt safety). Click Save Settings to persist changes.',
                  }),
                  draft.autoActions.length === 0
                    ? jsx('p', {
                        className: 'hw-hint',
                        children: 'No Auto-Actions configured for this route.',
                      })
                    : jsx('div', {
                        className: 'hw-connector-list',
                        children: draft.autoActions.map((action, idx) =>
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
                                          checked: Boolean(action.enabled),
                                          onCheckedChange: (val) =>
                                            updateAutoAction(idx, { enabled: Boolean(val) }),
                                          'aria-label': `Enable Auto-Action ${
                                            action.title || idx + 1
                                          } for ${routeId}`,
                                        }),
                                        jsx('span', { children: 'Enabled' }),
                                      ],
                                    }),
                                    jsx(Button, {
                                      type: 'button',
                                      size: 'sm',
                                      variant: 'outline',
                                      onClick: () => removeAutoAction(idx),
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
                                      maxLength: MAX_AUTO_ACTION_TITLE,
                                      placeholder: 'Auto-RSVP team standups',
                                      value: action.title,
                                      onChange: (e) =>
                                        updateAutoAction(idx, { title: e.target.value }),
                                      'aria-label': `Auto-Action ${idx + 1} title for ${routeId}`,
                                    }),
                                  ],
                                }),
                                (() => {
                                  const selectedSources = Array.isArray(action.sources)
                                    ? action.sources
                                    : []
                                  const sourceFilterOptions = normalizeSourceList([
                                    ...allSourceOptions,
                                    ...draft.customSources.map((entry) => entry.name),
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
                                                    toggleAutoActionSource(
                                                      idx,
                                                      sourceName,
                                                      Boolean(val)
                                                    ),
                                                  'aria-label': `Filter Auto-Action ${
                                                    action.title || idx + 1
                                                  } to source ${sourceName} for ${routeId}`,
                                                }),
                                                jsx('span', { children: sourceName }),
                                              ],
                                            },
                                            `aa-${action.id || idx}-src-${sourceName}`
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
                                      maxLength: MAX_AUTO_ACTION_INSTRUCTION,
                                      placeholder:
                                        'When a matching event or email arrives, execute this action directly and report a concise summary.',
                                      value: action.instruction,
                                      onChange: (e) =>
                                        updateAutoAction(idx, { instruction: e.target.value }),
                                      'aria-label': `Auto-Action ${idx + 1} instruction for ${routeId}`,
                                    }),
                                    jsx('span', {
                                      className: 'hw-char-count',
                                      children: `${action.instruction.length} / ${MAX_AUTO_ACTION_INSTRUCTION}`,
                                    }),
                                  ],
                                }),
                              ],
                            },
                            action.id || `auto-action-${idx}`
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
                        disabled: draft.autoActions.length >= MAX_AUTO_ACTIONS,
                        onClick: addAutoAction,
                        children: '+ Add Auto-Action',
                      }),
                      jsx('span', {
                        className: 'hw-hint',
                        children: `${draft.autoActions.length} / ${MAX_AUTO_ACTIONS} rules`,
                      }),
                    ],
                  }),
                ],
              }),

              /* 5. Inbox Sources (+ Nested Custom Connectors) */
              jsxs(CollapsibleSection, {
                title: 'Inbox Sources',
                summary: inboxSourcesSummary,
                open: sectionsOpen.inboxSources,
                onToggle: () => toggleSection('inboxSources'),
                children: [
                  jsx('div', {
                    className: 'hw-source-list',
                    children: allSourceOptions.map((sourceName) => {
                      const checked = draft.sources.includes(sourceName)
                      return jsxs(
                        'label',
                        {
                          className: 'hw-source-chip',
                          children: [
                            jsx(Checkbox, {
                              checked,
                              onCheckedChange: (val) => toggleSource(sourceName, Boolean(val)),
                              'aria-label': `Enable ${sourceName} for ${routeId}`,
                            }),
                            jsx('span', { children: sourceName }),
                          ],
                        },
                        sourceName
                      )
                    }),
                  }),

                  gcalEnabled
                    ? jsxs('div', {
                        className: 'hw-subpanel',
                        children: [
                          jsx('h4', {
                            className: 'hw-subpanel-title',
                            children: 'googlecalendar config',
                          }),
                          jsxs('div', {
                            className: 'hw-field-grid-3',
                            children: [
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'calendar_id' }),
                                  jsx(Input, {
                                    type: 'text',
                                    placeholder: 'primary',
                                    value: draft.gcalCalendarId,
                                    onChange: (e) =>
                                      updateDraft({ gcalCalendarId: e.target.value }),
                                  }),
                                ],
                              }),
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', {
                                    className: 'hw-label',
                                    children: 'lookahead_hours',
                                  }),
                                  jsx(Input, {
                                    type: 'number',
                                    min: 1,
                                    max: 720,
                                    step: 1,
                                    value: draft.gcalLookaheadHours,
                                    onChange: (e) =>
                                      updateDraft({ gcalLookaheadHours: e.target.value }),
                                  }),
                                ],
                              }),
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'max_results' }),
                                  jsx(Input, {
                                    type: 'number',
                                    min: 1,
                                    max: 100,
                                    step: 1,
                                    value: draft.gcalMaxResults,
                                    onChange: (e) =>
                                      updateDraft({ gcalMaxResults: e.target.value }),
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
                                  jsx('span', { className: 'hw-label', children: 'single_events' }),
                                  jsxs('span', {
                                    className: 'hw-checkbox-row',
                                    children: [
                                      jsx(Checkbox, {
                                        checked: Boolean(draft.gcalSingleEvents),
                                        onCheckedChange: (val) =>
                                          updateDraft({ gcalSingleEvents: Boolean(val) }),
                                        'aria-label': `Expand recurring events (single_events) for ${routeId}`,
                                      }),
                                      jsx('span', {
                                        children: 'Expand recurring series into instances',
                                      }),
                                    ],
                                  }),
                                ],
                              }),
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'order_by' }),
                                  jsx(Input, {
                                    type: 'text',
                                    placeholder: 'startTime',
                                    value: draft.gcalOrderBy,
                                    onChange: (e) =>
                                      updateDraft({ gcalOrderBy: e.target.value }),
                                    'aria-label': `Google Calendar order_by for ${routeId}`,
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
                                  jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                                  jsxs('span', {
                                    className: 'hw-checkbox-row',
                                    children: [
                                      jsx(Checkbox, {
                                        checked: Boolean(draft.gcalTrackVanished),
                                        onCheckedChange: (val) =>
                                          updateDraft({ gcalTrackVanished: Boolean(val) }),
                                        'aria-label': `Track vanished events (track_vanished) for ${routeId}`,
                                      }),
                                      jsx('span', {
                                        children: 'Refetch events that leave the poll window',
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
                                    children: 'max_refetch_per_poll',
                                  }),
                                  jsx(Input, {
                                    type: 'number',
                                    min: 1,
                                    max: 50,
                                    step: 1,
                                    placeholder: '10',
                                    value: draft.gcalMaxRefetchPerPoll,
                                    onChange: (e) =>
                                      updateDraft({ gcalMaxRefetchPerPoll: e.target.value }),
                                    'aria-label': `Google Calendar max_refetch_per_poll for ${routeId}`,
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
                                children: 'extra_params (JSON)',
                              }),
                              jsx(Textarea, {
                                rows: 2,
                                className: 'hw-json-textarea',
                                placeholder: '{"showDeleted": false}',
                                value: draft.gcalExtraParams,
                                onChange: (e) =>
                                  updateDraft({ gcalExtraParams: e.target.value }),
                                'aria-label': `Google Calendar extra_params JSON for ${routeId}`,
                              }),
                              (() => {
                                const check = parseJsonObject(
                                  draft.gcalExtraParams,
                                  'Google Calendar extra_params'
                                )
                                return check.ok
                                  ? null
                                  : jsx('span', {
                                      className: 'hw-status-err',
                                      role: 'alert',
                                      children: check.error,
                                    })
                              })(),
                            ],
                          }),
                        ],
                      })
                    : null,

                  gmailEnabled
                    ? jsxs('div', {
                        className: 'hw-subpanel',
                        children: [
                          jsx('h4', {
                            className: 'hw-subpanel-title',
                            children: 'gmail config',
                          }),
                          jsxs('div', {
                            className: 'hw-field-grid-2',
                            children: [
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'query' }),
                                  jsx(Input, {
                                    type: 'text',
                                    placeholder: 'in:inbox is:unread',
                                    value: draft.gmailQuery,
                                    onChange: (e) => updateDraft({ gmailQuery: e.target.value }),
                                  }),
                                ],
                              }),
                              jsxs('label', {
                                className: 'hw-field',
                                children: [
                                  jsx('span', { className: 'hw-label', children: 'max_results' }),
                                  jsx(Input, {
                                    type: 'number',
                                    min: 1,
                                    max: 100,
                                    step: 1,
                                    placeholder: '20',
                                    value: draft.gmailMaxResults,
                                    onChange: (e) =>
                                      updateDraft({ gmailMaxResults: e.target.value }),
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
                                  jsx('span', { className: 'hw-label', children: 'track_vanished' }),
                                  jsxs('span', {
                                    className: 'hw-checkbox-row',
                                    children: [
                                      jsx(Checkbox, {
                                        checked: Boolean(draft.gmailTrackVanished),
                                        onCheckedChange: (val) =>
                                          updateDraft({ gmailTrackVanished: Boolean(val) }),
                                        'aria-label': `Track vanished messages (track_vanished) for ${routeId}`,
                                      }),
                                      jsx('span', {
                                        children: 'Refetch messages that leave the query window',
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
                                    children: 'max_refetch_per_poll',
                                  }),
                                  jsx(Input, {
                                    type: 'number',
                                    min: 1,
                                    max: 50,
                                    step: 1,
                                    placeholder: '10',
                                    value: draft.gmailMaxRefetchPerPoll,
                                    onChange: (e) =>
                                      updateDraft({ gmailMaxRefetchPerPoll: e.target.value }),
                                    'aria-label': `Gmail max_refetch_per_poll for ${routeId}`,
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
                                children: 'extra_params (JSON)',
                              }),
                              jsx(Textarea, {
                                rows: 2,
                                className: 'hw-json-textarea',
                                placeholder: '{"include_spam_trash": false}',
                                value: draft.gmailExtraParams,
                                onChange: (e) =>
                                  updateDraft({ gmailExtraParams: e.target.value }),
                                'aria-label': `Gmail extra_params JSON for ${routeId}`,
                              }),
                              (() => {
                                const check = parseJsonObject(
                                  draft.gmailExtraParams,
                                  'Gmail extra_params'
                                )
                                return check.ok
                                  ? null
                                  : jsx('span', {
                                      className: 'hw-status-err',
                                      role: 'alert',
                                      children: check.error,
                                    })
                              })(),
                            ],
                          }),
                        ],
                      })
                    : null,

                  /* Nested CollapsibleSection: Custom Connectors */
                  jsxs(CollapsibleSection, {
                    title: 'Custom Connectors',
                    summary: customConnectorsSummary,
                    open: sectionsOpen.customConnectors,
                    onToggle: () => toggleSection('customConnectors'),
                    nested: true,
                    children: [
                      jsx('span', {
                        className: 'hw-hint',
                        children:
                          'Poll additional read-only Hermes connector tools (LIST, GET, FETCH, SEARCH, QUERY, READ). Write/mutation tools are rejected. Click Save Settings to persist changes.',
                      }),
                      draft.customSources.length === 0
                        ? jsx('p', {
                            className: 'hw-hint',
                            children: 'No custom connectors configured for this route.',
                          })
                        : jsx('div', {
                            className: 'hw-connector-list',
                            children: draft.customSources.map((src, idx) => {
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
                                              onChange: (e) =>
                                                updateCustomSource(idx, { name: e.target.value }),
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
                                              onChange: (e) =>
                                                updateCustomSource(idx, { tool: e.target.value }),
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
                                          onChange: (e) =>
                                            updateCustomSource(idx, { paramsText: e.target.value }),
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
                                      connectorFeedback.kind === 'error'
                                        ? 'hw-status-err'
                                        : 'hw-status-ok',
                                    children: connectorFeedback.text,
                                  })
                                : null,
                            ],
                          }),
                        ],
                      }),
                    ],
                  }),
                ],
              }),
            ],
          }),

          /* 5. Active Follow-Up Timers */
          jsxs(CollapsibleSection, {
            title: 'Active Follow-Up Timers',
            summary: timersSummary,
            open: sectionsOpen.timers,
            onToggle: () => toggleSection('timers'),
            children: [
              activeTimers.length === 0
                ? jsx('p', { className: 'hw-hint', children: 'No pending follow-up timers.' })
                : jsx('div', {
                    className: 'hw-timer-list',
                    children: activeTimers.map((timer) => {
                      const itemSource =
                        typeof timer.item_source === 'string' && timer.item_source.trim()
                          ? timer.item_source.trim()
                          : ''
                      const itemId =
                        typeof timer.item_id === 'string' && timer.item_id.trim()
                          ? timer.item_id.trim()
                          : ''
                      const snapshot =
                        timer && timer.item_snapshot && typeof timer.item_snapshot === 'object'
                          ? timer.item_snapshot
                          : null
                      const inboxMeta =
                        snapshot && snapshot.metadata && typeof snapshot.metadata === 'object'
                          ? snapshot.metadata
                          : null
                      const linkedTitle = inboxMeta
                        ? [inboxMeta.title, inboxMeta.subject, inboxMeta.summary, inboxMeta.label].find(
                            (v) => typeof v === 'string' && v.trim()
                          ) || ''
                        : ''
                      const linkedSender = inboxMeta
                        ? [inboxMeta.sender, inboxMeta.organizer].find(
                            (v) => typeof v === 'string' && v.trim()
                          ) || ''
                        : ''
                      return jsxs(
                        'div',
                        {
                          className: 'hw-timer-row',
                          children: [
                            jsxs('div', {
                              className: 'hw-timer-info',
                              children: [
                                jsx('span', { className: 'hw-timer-title', children: timer.title }),
                                jsxs('span', {
                                  className: 'hw-timer-meta',
                                  children: [
                                    `Due: ${formatTimestamp(timer.due_at)} · ID: `,
                                    jsx('code', { className: 'hw-mono', children: timer.id }),
                                  ],
                                }),
                                itemSource && itemId
                                  ? jsxs('span', {
                                      className: 'hw-timer-meta',
                                      children: [
                                        `Item: ${itemSource} · `,
                                        jsx('code', {
                                          className: 'hw-mono',
                                          children: itemId,
                                        }),
                                        snapshot && snapshot.found === false
                                          ? ' · Reference only'
                                          : [
                                              linkedTitle,
                                              linkedSender ? `(${linkedSender})` : '',
                                            ]
                                              .filter(Boolean)
                                              .join(' ')
                                            ? ` · ${[
                                                linkedTitle,
                                                linkedSender ? `(${linkedSender})` : '',
                                              ]
                                                .filter(Boolean)
                                                .join(' ')}`
                                            : '',
                                      ],
                                    })
                                  : null,
                              ],
                            }),
                            jsx(Button, {
                              type: 'button',
                              size: 'sm',
                              variant: 'outline',
                              disabled: cancellingTimerId === timer.id,
                              onClick: () => void handleCancelTimer(timer.id),
                              children: cancellingTimerId === timer.id ? 'Cancelling…' : 'Cancel',
                            }),
                          ],
                        },
                        timer.id
                      )
                    }),
                  }),
              jsxs('form', {
                onSubmit: handleAddTimer,
                className: 'hw-inline-form',
                children: [
                  jsxs('label', {
                    className: 'hw-field hw-inline-grow',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'Add Follow-up' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: 'Check whether the dentist confirmed Thursday',
                        value: followupTitle,
                        onChange: (e) => {
                          setTimerFeedback(null)
                          setFollowupTitle(e.target.value)
                        },
                        'aria-label': `Follow-up title for ${routeId}`,
                      }),
                    ],
                  }),
                  jsxs('label', {
                    className: 'hw-field hw-inline-delay',
                    children: [
                      jsx('span', { className: 'hw-label', children: 'Delay (e.g. 1h30m, 45m, 2d)' }),
                      jsx(Input, {
                        type: 'text',
                        placeholder: '1h30m',
                        value: followupDelay,
                        onChange: (e) => {
                          setTimerFeedback(null)
                          setFollowupDelay(e.target.value)
                        },
                        'aria-label': `Follow-up delay for ${routeId}`,
                      }),
                    ],
                  }),
                  jsx(Button, {
                    type: 'submit',
                    size: 'sm',
                    disabled: addingTimer,
                    children: addingTimer ? 'Adding…' : 'Add',
                  }),
                ],
              }),
              timerFeedback
                ? jsx('span', {
                    role: timerFeedback.kind === 'error' ? 'alert' : 'status',
                    className:
                      timerFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                    children: timerFeedback.text,
                  })
                : null,
            ],
          }),

          /* 6. Recent Wake Runs & Source Errors */
          jsxs(CollapsibleSection, {
            title: 'Recent Wake Runs & Source Errors',
            summary: runsSummary,
            summaryTone: runsSummaryTone,
            open: sectionsOpen.runs,
            onToggle: () => toggleSection('runs'),
            children: [
              runsError
                ? jsxs('div', {
                    className: 'hw-status-bar',
                    role: 'alert',
                    children: [
                      jsx('span', { className: 'hw-status-err', children: runsError }),
                      jsx(Button, {
                        type: 'button',
                        size: 'sm',
                        variant: 'outline',
                        disabled: runsLoading,
                        onClick: () => void fetchRunsPage(runsOffset),
                        children: 'Retry',
                      }),
                    ],
                  })
                : null,
              runsTotal === 0 && runsPage.length === 0
                ? jsx('p', { className: 'hw-hint', children: 'No wake runs recorded yet.' })
                : jsx('div', {
                    className: 'hw-runs-table-wrap',
                    children: jsxs('table', {
                      className: 'hw-runs-table',
                      children: [
                        jsx('thead', {
                          children: jsxs('tr', {
                            children: [
                              jsx('th', { children: 'Trigger' }),
                              jsx('th', { children: 'Decision' }),
                              jsx('th', { children: 'Fetched' }),
                              jsx('th', { children: 'Changed' }),
                              jsx('th', { children: 'Due Timers' }),
                              jsx('th', { children: 'Finished' }),
                              jsx('th', { children: 'Source Errors' }),
                            ],
                          }),
                        }),
                        jsx('tbody', {
                          children: runsPage.flatMap((run) => {
                            const errs = Array.isArray(run.source_errors) ? run.source_errors : []
                            const isExpanded = expandedRunId === run.id
                            const rows = [
                              jsxs(
                                'tr',
                                {
                                  className: isExpanded
                                    ? 'hw-run-row hw-run-row-selected'
                                    : 'hw-run-row',
                                  onClick: () => handleToggleRun(run.id),
                                  title: 'Click to inspect run trace',
                                  children: [
                                    jsxs('td', {
                                      children: [
                                        jsx('span', {
                                          className: 'hw-run-chevron',
                                          'aria-hidden': 'true',
                                          children: isExpanded ? '▾' : '▸',
                                        }),
                                        run.trigger || 'poll',
                                      ],
                                    }),
                                    jsx('td', {
                                      children: jsx(Badge, {
                                        variant: decisionVariant(run.decision),
                                        children: run.decision || 'unknown',
                                      }),
                                    }),
                                    jsx('td', {
                                      children:
                                        run.fetched_items != null
                                          ? String(run.fetched_items)
                                          : '—',
                                    }),
                                    jsx('td', { children: String(run.changed_events ?? 0) }),
                                    jsx('td', { children: String(run.due_timers ?? 0) }),
                                    jsx('td', { children: formatTimestamp(run.finished_at) }),
                                    jsx('td', {
                                      children:
                                        errs.length === 0
                                          ? '—'
                                          : jsx('ul', {
                                              className: 'hw-error-list',
                                              children: errs.map((errItem, idx) =>
                                                jsx(
                                                  'li',
                                                  { children: formatSourceError(errItem) },
                                                  `${run.id}-err-${idx}`
                                                )
                                              ),
                                            }),
                                    }),
                                  ],
                                },
                                String(run.id)
                              ),
                            ]
                            if (isExpanded) {
                              rows.push(
                                jsx(
                                  'tr',
                                  {
                                    children: jsx('td', {
                                      colSpan: 7,
                                      className: 'hw-run-detail-cell',
                                      children: jsx(RunInspectorPanel, {
                                        detail: runDetails[run.id] || null,
                                        loading: loadingRunId === run.id,
                                        error: runDetailErrors[run.id] || null,
                                        onRetry: () => void fetchRunDetail(run.id),
                                      }),
                                    }),
                                  },
                                  `${run.id}-detail`
                                )
                              )
                            }
                            return rows
                          }),
                        }),
                      ],
                    }),
                  }),
              runsTotal > 0
                ? jsxs('div', {
                    className: 'hw-pagination',
                    children: [
                      jsx('span', {
                        children:
                          runsPage.length > 0
                            ? `Showing ${runsOffset + 1}–${runsOffset + runsPage.length} of ${runsTotal}${runsLoading ? ' (Loading…)' : ''}`
                            : `Showing 0 of ${runsTotal}${runsLoading ? ' (Loading…)' : ''}`,
                      }),
                      jsxs('div', {
                        className: 'hw-pagination-actions',
                        children: [
                          jsx(Button, {
                            type: 'button',
                            size: 'sm',
                            variant: 'outline',
                            disabled: runsLoading || runsOffset <= 0,
                            onClick: () => handleChangeRunsPage(runsOffset - RUNS_PAGE_SIZE),
                            children: 'Prev',
                          }),
                          jsx(Button, {
                            type: 'button',
                            size: 'sm',
                            variant: 'outline',
                            disabled: runsLoading || runsOffset + runsPage.length >= runsTotal,
                            onClick: () => handleChangeRunsPage(runsOffset + RUNS_PAGE_SIZE),
                            children: 'Next',
                          }),
                        ],
                      }),
                    ],
                  })
                : null,
            ],
          }),
        ],
      }),
    ],
  })
}
