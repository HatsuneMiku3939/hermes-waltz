import { useCallback, useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import {
  DEFAULT_TRIAGE_TIMEOUT_SEC,
  EMPTY_MODEL_OPTIONS,
  MAX_AUTO_ACTIONS,
  MAX_TRIAGE_RULES,
  RUNS_PAGE_SIZE,
} from '../constants.mjs'
import {
  createEmptyAutoActionDraft,
  createEmptyTriageRuleDraft,
  emptyNewConnectorDraft,
  initialDraft,
} from '../drafts.mjs'
import {
  errorMessage,
  formatPollInterval,
  formatTimersSummary,
  normalizeSourceList,
  summarizeDeliveryHealth,
} from '../formatters.mjs'
import { exportRouteBackupJson } from './route-card/RouteBackupModal.mjs'
import { RouteActivitySection, RouteHeaderSection } from './route-card/RouteStatusSection.mjs'
import { ScheduleDeliverySection } from './route-card/ScheduleDeliverySection.mjs'
import { SourceConfigSection } from './route-card/SourceConfigSection.mjs'
import {
  appendRuleDraft,
  formatRuleListSummary,
  patchRuleDraft,
  removeRuleDraft,
  toggleRuleDraftSource,
} from './route-card/ruleHelpers.mjs'
import {
  buildRouteSettingsPayload,
  validateNewConnectorDraft,
} from './route-card/settingsValidation.mjs'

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
  const [healthReport, setHealthReport] = useState(() =>
    entry.health && typeof entry.health === 'object' ? entry.health : null
  )
  const [healthOpen, setHealthOpen] = useState(false)
  const [healthLoading, setHealthLoading] = useState(false)
  const [healthError, setHealthError] = useState(null)
  const [exportingBackup, setExportingBackup] = useState(false)
  const [backupOpen, setBackupOpen] = useState(false)

  const handleExportBackup = async () => {
    setExportingBackup(true)
    setSaveFeedback(null)
    try {
      const { filename } = await exportRouteBackupJson(ctx, routeId)
      setSaveFeedback({ kind: 'ok', text: `Exported ${filename}.` })
    } catch (err) {
      setSaveFeedback({ kind: 'error', text: errorMessage(err, 'Failed to export backup.') })
    } finally {
      setExportingBackup(false)
    }
  }

  const handleBackupApplied = async (appliedRoute) => {
    if (appliedRoute) {
      setDraft(initialDraft(appliedRoute))
    }
    setSaveFeedback({ kind: 'ok', text: 'Backup applied.' })
    await onRefresh()
  }

  useEffect(() => {
    setHealthReport(entry.health && typeof entry.health === 'object' ? entry.health : null)
    setHealthError(null)
  }, [entry.health, refreshNonce])

  const handleRefreshHealth = useCallback(async () => {
    if (!routeId) {
      return
    }
    setHealthLoading(true)
    setHealthError(null)
    try {
      const data = await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/health')
      if (data && typeof data === 'object') {
        setHealthReport(data)
      }
    } catch (err) {
      setHealthError(errorMessage(err, 'Failed to refresh route health.'))
    } finally {
      setHealthLoading(false)
    }
  }, [ctx, routeId])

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
    'schedule', 'dailyBrief', 'triage', 'triageRules', 'autoActions',
    'inboxSources', 'customConnectors', 'timers', 'runs',
  ]
  const allExpanded = allSectionKeys.every((key) => Boolean(sectionsOpen[key]))
  const handleToggleAllSections = () => {
    const nextOpen = !allExpanded
    setSectionsOpen(Object.fromEntries(allSectionKeys.map((key) => [key, nextOpen])))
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
      const next = appendRuleDraft(prev.triageRules, MAX_TRIAGE_RULES, createEmptyTriageRuleDraft)
      return next === prev.triageRules ? prev : Object.assign({}, prev, { triageRules: next })
    })
  }

  const updateTriageRule = (index, patch) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, { triageRules: patchRuleDraft(prev.triageRules, index, patch) })
    )
  }

  const toggleTriageRuleSource = (index, sourceName, checked) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, {
        triageRules: toggleRuleDraftSource(prev.triageRules, index, sourceName, checked),
      })
    )
  }

  const removeTriageRule = (index) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, { triageRules: removeRuleDraft(prev.triageRules, index) })
    )
  }

  const addAutoAction = () => {
    setSaveFeedback(null)
    setDraft((prev) => {
      const next = appendRuleDraft(prev.autoActions, MAX_AUTO_ACTIONS, createEmptyAutoActionDraft)
      return next === prev.autoActions ? prev : Object.assign({}, prev, { autoActions: next })
    })
  }

  const updateAutoAction = (index, patch) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, { autoActions: patchRuleDraft(prev.autoActions, index, patch) })
    )
  }

  const toggleAutoActionSource = (index, sourceName, checked) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, {
        autoActions: toggleRuleDraftSource(prev.autoActions, index, sourceName, checked),
      })
    )
  }

  const removeAutoAction = (index) => {
    setSaveFeedback(null)
    setDraft((prev) =>
      Object.assign({}, prev, { autoActions: removeRuleDraft(prev.autoActions, index) })
    )
  }

  const handleAddConnectorSource = () => {
    setConnectorFeedback(null)
    setSaveFeedback(null)

    const result = validateNewConnectorDraft(newConnector, draft.customSources)
    if (!result.ok) {
      setConnectorFeedback({ kind: 'error', text: result.error })
      return
    }

    setDraft((prev) =>
      Object.assign({}, prev, {
        customSources: [...prev.customSources, result.value],
      })
    )
    setNewConnector(emptyNewConnectorDraft())
    setConnectorFeedback({
      kind: 'ok',
      text: `Added "${result.value.name}" to draft. Click Save Settings to apply.`,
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

    const result = buildRouteSettingsPayload(draft, route, availableSources)
    if (!result.ok) {
      setSaveFeedback({ kind: 'error', text: result.error })
      return
    }

    setSaving(true)
    try {
      await ctx.rest('/routes/' + encodeURIComponent(routeId), {
        method: 'PUT',
        body: result.body,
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

  const { activeCount: activeTriageRulesCount, summary: triageRulesSummary } =
    formatRuleListSummary(draft.triageRules, 'rule')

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

  const { summary: autoActionsSummary } = formatRuleListSummary(draft.autoActions, 'action')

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

  const timersSummary = formatTimersSummary(activeTimers)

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
      jsx(RouteHeaderSection, {
        ctx,
        route,
        routeId,
        trackedCount,
        activeTimersCount: activeTimers.length,
        isDirty,
        pendingManualWake,
        routeSourceErrorsCount: routeSourceErrors.length,
        deliveryWarning,
        waking,
        saving,
        deleting,
        confirmingDelete,
        setConfirmingDelete,
        allExpanded,
        handleWakeNow,
        handleSaveSettings,
        handleToggleAllSections,
        handleDeleteRoute,
        wakeFeedback,
        saveFeedback,
        copiedRebindPrompt,
        handleCopyRebindPrompt,
        stats24h,
        stats7d,
        pendingOutboxCount,
        healthReport,
        healthOpen,
        healthLoading,
        healthError,
        onToggleHealth: () => setHealthOpen((prev) => !prev),
        onRefreshHealth: handleRefreshHealth,
        exportingBackup,
        backupOpen,
        onExportBackup: handleExportBackup,
        onToggleBackup: () => setBackupOpen((prev) => !prev),
        onBackupApplied: handleBackupApplied,
      }),
      jsxs('div', {
        className: 'hw-card-body',
        children: [
          jsxs('form', {
            onSubmit: handleSaveSettings,
            className: 'hw-settings-form',
            children: [
              jsx(ScheduleDeliverySection, {
                routeId,
                draft,
                updateDraft,
                sectionsOpen,
                toggleSection,
                scheduleSummary,
                dailyBriefSummary,
                triageSummary,
                triageRulesSummary,
                autoActionsSummary,
                defaultProvider,
                defaultModel,
                registeredProviders,
                hasSavedFallbackProvider,
                availableModels,
                hasSavedFallbackModel,
                triageModelHint,
                allSourceOptions,
                addTriageRule,
                updateTriageRule,
                toggleTriageRuleSource,
                removeTriageRule,
                addAutoAction,
                updateAutoAction,
                toggleAutoActionSource,
                removeAutoAction,
              }),
              jsx(SourceConfigSection, {
                routeId,
                draft,
                updateDraft,
                allSourceOptions,
                toggleSource,
                inboxSourcesSummary,
                customConnectorsSummary,
                sectionsOpen,
                toggleSection,
                updateCustomSource,
                removeCustomSource,
                newConnector,
                setNewConnector,
                connectorFeedback,
                setConnectorFeedback,
                handleAddConnectorSource,
              }),
            ],
          }),
          jsx(RouteActivitySection, {
            ctx,
            routeId,
            sectionsOpen,
            toggleSection,
            timersSummary,
            activeTimers,
            cancellingTimerId,
            handleCancelTimer,
            handleAddTimer,
            followupTitle,
            setFollowupTitle,
            followupDelay,
            setFollowupDelay,
            addingTimer,
            timerFeedback,
            setTimerFeedback,
            runsSummary,
            runsSummaryTone,
            runsError,
            runsLoading,
            runsOffset,
            runsTotal,
            runsPage,
            fetchRunsPage,
            expandedRunId,
            handleToggleRun,
            runDetails,
            loadingRunId,
            runDetailErrors,
            fetchRunDetail,
            handleChangeRunsPage,
          }),
        ],
      }),
    ],
  })
}
