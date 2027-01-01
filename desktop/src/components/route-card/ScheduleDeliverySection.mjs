import { Input, Switch, Textarea } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import {
  DEFAULT_BRIEF_INSTRUCTIONS,
  DEFAULT_TRIAGE_INSTRUCTIONS,
  DEFAULT_TRIAGE_TIMEOUT_SEC,
  MAX_AUTO_ACTION_INSTRUCTION,
  MAX_AUTO_ACTION_TITLE,
  MAX_AUTO_ACTIONS,
  MAX_INSTRUCTIONS,
  MAX_TRIAGE_RULE_INSTRUCTION,
  MAX_TRIAGE_RULE_TITLE,
  MAX_TRIAGE_RULES,
  MAX_TRIAGE_TIMEOUT_SEC,
  MAX_WORKSPACE_DIR,
  MIN_TRIAGE_TIMEOUT_SEC,
  TRIAGE_CONTEXT_DETAIL_PRESETS,
  normalizeTriageContextDetail,
} from '../../constants.mjs'
import { CollapsibleSection } from '../CollapsibleSection.mjs'
import { RuleListSection } from './RuleListSection.mjs'

export function ScheduleDeliverySection({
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
}) {
  return [
    /* 1. Schedule & Quiet Hours */
    jsxs(
      CollapsibleSection,
      {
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
      },
      'schedule'
    ),

    /* 2. Daily Brief */
    jsxs(
      CollapsibleSection,
      {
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
                onCheckedChange: (val) => updateDraft({ dailyBriefEnabled: Boolean(val) }),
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
      },
      'dailyBrief'
    ),

    /* 3. Triage */
    jsxs(
      CollapsibleSection,
      {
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
                children: 'Triage Context Detail',
              }),
              jsxs('select', {
                className: 'hw-select',
                value: normalizeTriageContextDetail(draft.triageContextDetail),
                onChange: (e) => {
                  updateDraft({
                    triageContextDetail: normalizeTriageContextDetail(e.target.value),
                  })
                },
                'aria-label': `Triage context detail for ${routeId}`,
                children: TRIAGE_CONTEXT_DETAIL_PRESETS.map((preset) =>
                  jsx(
                    'option',
                    {
                      value: preset.value,
                      children: preset.label,
                    },
                    preset.value
                  )
                ),
              }),
              jsx('span', {
                className: 'hw-hint',
                children:
                  'Controls snippet length during source ingestion and Daily Briefs, plus <reference_context> and auto-action preview budgets.',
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
                          registeredProviders.find((provider) => provider.slug === targetSlug) ||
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
          jsx(RuleListSection, {
            nested: true,
            title: 'Triage Rules',
            summary: triageRulesSummary,
            open: sectionsOpen.triageRules,
            onToggle: () => toggleSection('triageRules'),
            description:
              'Source-scoped triage rules appended to triage context alongside common Triage Instructions when enabled and matching the changed items’ sources (leave Sources empty for all sources). Click Save Settings to persist changes.',
            emptyText: 'No Triage Rules configured for this route.',
            addLabel: '+ Add Triage Rule',
            itemLabel: 'Triage Rule',
            keyPrefix: 'triage-rule',
            sourceKeyPrefix: 'tr',
            maxCount: MAX_TRIAGE_RULES,
            maxTitleLength: MAX_TRIAGE_RULE_TITLE,
            maxInstructionLength: MAX_TRIAGE_RULE_INSTRUCTION,
            titlePlaceholder: 'Prioritize VIP sender emails',
            instructionPlaceholder:
              'Describe when items from the selected sources should interrupt or stay silent.',
            routeId,
            rules: draft.triageRules,
            allSourceOptions,
            customSources: draft.customSources,
            onAdd: addTriageRule,
            onUpdate: updateTriageRule,
            onToggleSource: toggleTriageRuleSource,
            onRemove: removeTriageRule,
          }),
        ],
      },
      'triage'
    ),

    /* 4. Auto-Actions */
    jsx(
      RuleListSection,
      {
        title: 'Auto-Actions',
        summary: autoActionsSummary,
        open: sectionsOpen.autoActions,
        onToggle: () => toggleSection('autoActions'),
        description:
          'Enabled rules are injected when Waltz wakes the bound channel after triage so Hermes can execute matching actions without asking first (still respecting channel approvals and untrusted-excerpt safety). Click Save Settings to persist changes.',
        emptyText: 'No Auto-Actions configured for this route.',
        addLabel: '+ Add Auto-Action',
        itemLabel: 'Auto-Action',
        keyPrefix: 'auto-action',
        sourceKeyPrefix: 'aa',
        maxCount: MAX_AUTO_ACTIONS,
        maxTitleLength: MAX_AUTO_ACTION_TITLE,
        maxInstructionLength: MAX_AUTO_ACTION_INSTRUCTION,
        titlePlaceholder: 'Auto-RSVP team standups',
        instructionPlaceholder:
          'When a matching event or email arrives, execute this action directly and report a concise summary.',
        routeId,
        rules: draft.autoActions,
        allSourceOptions,
        customSources: draft.customSources,
        onAdd: addAutoAction,
        onUpdate: updateAutoAction,
        onToggleSource: toggleAutoActionSource,
        onRemove: removeAutoAction,
      },
      'autoActions'
    ),
  ]
}
