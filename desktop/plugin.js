/**
 * Hermes Waltz - Native Hermes Gateway Webapp / Desktop sidebar plugin.
 *
 * GENERATED FILE - DO NOT EDIT DIRECTLY.
 * Edit modular sources under desktop/src/ and rebuild via:
 *   node scripts/build_desktop_plugin.mjs
 *
 * Uncompiled single-file ESM loaded directly by Hermes Desktop / Webapp.
 * Uses only the three allowed module specifiers, jsx()/jsxs() calls (no JSX
 * syntax), and Hermes CSS theme variables (zero hex or rgb literals).
 */

import {
  Badge,
  Button,
  Checkbox,
  Input,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  Switch,
  Textarea,
  host,
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Fragment, jsx, jsxs } from 'react/jsx-runtime'

// --- constants.mjs ---

const ROUTE = '/hermes-waltz'
const STYLE_ID = 'hermes-waltz-styles'
const MAX_INSTRUCTIONS = 10000
const MAX_WORKSPACE_DIR = 1024
const MAX_TRIAGE_MODEL = 200
const MAX_TRIAGE_PROVIDER = 100
const MAX_AUTO_ACTIONS = 100
const MAX_AUTO_ACTION_TITLE = 120
const MAX_AUTO_ACTION_INSTRUCTION = 3000
const MAX_TRIAGE_RULES = 100
const MAX_TRIAGE_RULE_TITLE = 120
const MAX_TRIAGE_RULE_INSTRUCTION = 3000
const DEFAULT_TRIAGE_TIMEOUT_SEC = 300
const MIN_TRIAGE_TIMEOUT_SEC = 10
const MAX_TRIAGE_TIMEOUT_SEC = 1800
const DEFAULT_TRIAGE_CONTEXT_DETAIL = 'medium'
const TRIAGE_CONTEXT_DETAIL_PRESETS = [
  { value: 'low', label: 'Low (200 chars)' },
  { value: 'medium', label: 'Medium (400 chars, default)' },
  { value: 'high', label: 'High (800 chars)' },
]
const TRIAGE_CONTEXT_DETAIL_OPTIONS = TRIAGE_CONTEXT_DETAIL_PRESETS.map(
  (preset) => preset.value
)

function normalizeTriageContextDetail(raw, fallback = DEFAULT_TRIAGE_CONTEXT_DETAIL) {
  if (typeof raw !== 'string') {
    return fallback
  }
  const normalized = raw.trim().toLowerCase()
  return TRIAGE_CONTEXT_DETAIL_OPTIONS.includes(normalized) ? normalized : fallback
}
const RUNS_PAGE_SIZE = 20
const DEFAULT_BRIEF_INSTRUCTIONS =
  "Summarize today's schedule in chronological order, highlight urgent unread emails and active follow-up timers, and keep the briefing concise."
const DEFAULT_TRIAGE_INSTRUCTIONS =
  'Interrupt only for time-sensitive or context-switching items (imminent schedule changes, urgent requests, important reservations/deliveries). Stay silent for newsletters, promotions, and routine FYIs.'

const EMPTY_MODEL_OPTIONS = {
  defaultProvider: '',
  defaultModel: '',
  registeredProviders: [],
}

// --- styles.mjs ---

const CSS = `
.hw-page {
  height: 100%;
  overflow-y: auto;
  background: var(--ui-surface-background);
  color: var(--ui-text-primary);
  font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
}

.hw-container {
  max-width: 1040px;
  margin: 0 auto;
  padding: 24px 28px 48px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.hw-header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--ui-stroke-secondary);
}

.hw-header-left {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.hw-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.hw-title {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ui-text-primary);
}

.hw-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--ui-text-secondary);
}

.hw-header-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.hw-mono {
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 11.5px;
}

.hw-db-badge {
  max-width: min(440px, 100%);
  min-width: 0;
  overflow: hidden;
}

.hw-db-badge-text {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hw-card {
  background: var(--ui-surface-secondary);
  border: 1px solid var(--ui-stroke-secondary);
  border-radius: 12px;
  overflow: hidden;
}

.hw-card-header {
  padding: 16px 20px;
  border-bottom: 1px solid var(--ui-stroke-secondary);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-card-header-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.hw-card-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.hw-route-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-card-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.hw-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 6px 16px;
  font-size: 12px;
  color: var(--ui-text-secondary);
}

.hw-meta-item {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.hw-meta-label {
  color: var(--ui-text-quaternary);
  flex-shrink: 0;
}

.hw-code-pill {
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--ui-surface-background);
  border: 1px solid var(--ui-stroke-secondary);
  color: var(--ui-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hw-stats-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--ui-surface-background);
  border: 1px solid var(--ui-stroke-secondary);
  font-size: 11.5px;
  color: var(--ui-text-secondary);
}

.hw-stats-window {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.hw-stats-label {
  font-weight: 600;
  color: var(--ui-text-quaternary);
  flex-shrink: 0;
}

.hw-stats-warn {
  color: var(--ui-red, var(--ui-text-primary));
  font-weight: 500;
}

.hw-card-body {
  padding: 16px 20px 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-settings-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-collapsible {
  border: 1px solid var(--ui-stroke-secondary);
  border-radius: 9px;
  background: var(--ui-surface-secondary);
  overflow: hidden;
}

.hw-collapsible-nested {
  margin-left: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  border-left: 3px solid var(--ui-stroke-secondary);
  border-radius: 8px;
  background: var(--ui-surface-background);
}

.hw-collapsible-trigger {
  width: 100%;
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 14px;
  border: 0;
  background: transparent;
  color: var(--ui-text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.hw-collapsible-trigger:hover {
  background: var(--ui-surface-background);
}

.hw-collapsible-nested > .hw-collapsible-trigger:hover {
  background: var(--ui-surface-secondary);
}

.hw-collapsible-trigger:focus-visible {
  outline: 2px solid var(--ui-accent, var(--ui-text-primary));
  outline-offset: -2px;
}

.hw-collapsible-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  min-width: 0;
}

.hw-collapsible-chevron {
  display: inline-block;
  width: 14px;
  font-size: 12px;
  color: var(--ui-text-secondary);
  flex-shrink: 0;
}

.hw-collapsible-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-collapsible-nested .hw-collapsible-title {
  font-size: 13px;
}

.hw-collapsible-summary {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--ui-text-secondary);
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hw-collapsible-nested .hw-collapsible-summary {
  background: var(--ui-surface-secondary);
}

.hw-collapsible-summary-warn {
  color: var(--ui-red, var(--ui-text-primary));
  border-color: var(--ui-red, var(--ui-stroke-secondary));
}

@media (max-width: 520px) {
  .hw-collapsible-trigger {
    flex-wrap: wrap;
  }

  .hw-collapsible-left {
    flex-shrink: 1;
  }
}

.hw-collapsible-body {
  padding: 14px 16px;
  border-top: 1px solid var(--ui-stroke-secondary);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hw-subsection-divider {
  padding-top: 12px;
  border-top: 1px solid var(--ui-stroke-secondary);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--ui-stroke-secondary);
}

.hw-section-first {
  padding-top: 0;
  border-top: 0;
}

.hw-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-section-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-field-grid-3 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}

.hw-field-grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}

.hw-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.hw-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--ui-text-secondary);
}

.hw-hint {
  font-size: 11.5px;
  color: var(--ui-text-quaternary);
}

.hw-source-list {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.hw-source-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 11px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  font-size: 13px;
  color: var(--ui-text-primary);
  cursor: pointer;
  user-select: none;
}

.hw-source-chip-sm {
  gap: 6px;
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 12px;
}

.hw-field-label-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-subpanel {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-subpanel-title {
  margin: 0;
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--ui-text-secondary);
}

.hw-checkbox-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--ui-text-primary);
  cursor: pointer;
  user-select: none;
  padding-top: 4px;
}

.hw-connector-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-connector-card {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-connector-card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-json-textarea {
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 12px;
}

.hw-select {
  width: 100%;
  padding: 7px 10px;
  border-radius: 7px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  color: var(--ui-text-primary);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.4;
}

.hw-select:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.hw-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.hw-switch-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.hw-status-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.hw-status-ok {
  font-size: 12px;
  color: var(--ui-accent, var(--ui-text-primary));
}

.hw-status-err {
  font-size: 12px;
  color: var(--ui-red, var(--ui-text-primary));
}

.hw-wake-queued {
  font-size: 12px;
  font-weight: 500;
  color: var(--ui-accent, var(--ui-text-primary));
}

.hw-delivery-banner {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-red, var(--ui-stroke-secondary));
  border-left: 3px solid var(--ui-red, var(--ui-stroke-secondary));
  background: var(--ui-surface-background);
}

.hw-delivery-banner-verifying {
  border-color: var(--ui-accent, var(--ui-stroke-secondary));
  border-left-color: var(--ui-accent, var(--ui-stroke-secondary));
}

.hw-delivery-banner-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-delivery-banner-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ui-red, var(--ui-text-primary));
}

.hw-delivery-banner-verifying .hw-delivery-banner-title {
  color: var(--ui-accent, var(--ui-text-primary));
}

.hw-delivery-banner-msg {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--ui-text-primary);
}

.hw-delivery-banner-meta {
  font-size: 11.5px;
  color: var(--ui-text-secondary);
}

.hw-delivery-banner-hint {
  font-size: 12px;
  color: var(--ui-text-secondary);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.hw-delivery-prompt {
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--ui-surface-secondary);
  border: 1px solid var(--ui-stroke-secondary);
  color: var(--ui-text-primary);
}

.hw-timer-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hw-timer-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
}

.hw-timer-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.hw-timer-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--ui-text-primary);
}

.hw-timer-meta {
  font-size: 11.5px;
  color: var(--ui-text-secondary);
}

.hw-inline-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
}

.hw-inline-grow {
  flex: 1 1 220px;
}

.hw-inline-delay {
  width: 210px;
}

.hw-runs-table-wrap {
  width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ui-stroke-secondary);
  border-radius: 8px;
  background: var(--ui-surface-background);
}

.hw-pagination {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: var(--ui-text-secondary);
}

.hw-pagination-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.hw-runs-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.hw-runs-table th,
.hw-runs-table td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--ui-stroke-secondary);
  vertical-align: top;
}

.hw-runs-table tr:last-child td {
  border-bottom: 0;
}

.hw-runs-table th {
  font-weight: 600;
  color: var(--ui-text-secondary);
  background: var(--ui-surface-secondary);
  white-space: nowrap;
}

.hw-run-row {
  cursor: pointer;
}

.hw-run-row:hover {
  background: var(--ui-surface-secondary);
}

.hw-run-row-selected {
  background: var(--ui-surface-secondary);
}

.hw-run-chevron {
  display: inline-block;
  width: 14px;
  margin-right: 6px;
  color: var(--ui-text-secondary);
}

.hw-run-detail-cell {
  padding: 0;
  background: var(--ui-surface-secondary);
}

.hw-inspector {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-inspector-block {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hw-inspector-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-inspector-title {
  margin: 0;
  font-size: 11.5px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--ui-text-secondary);
}

.hw-inspector-kv {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 14px;
  font-size: 12px;
  color: var(--ui-text-primary);
}

.hw-inspector-reason {
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--ui-text-primary);
  word-break: break-word;
}

.hw-inspector-items {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hw-inspector-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
  font-size: 12px;
}

.hw-inspector-item-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.hw-inspector-item-title {
  font-weight: 500;
  color: var(--ui-text-primary);
  word-break: break-word;
}

.hw-inspector-item-clickable {
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.hw-inspector-item-clickable:hover,
.hw-inspector-item-clickable:focus-visible,
.hw-inspector-item-selected {
  border-color: var(--ui-accent, var(--ui-text-primary));
  background: var(--ui-surface-background);
}

.hw-inspector-item-clickable:focus-visible {
  outline: 2px solid var(--ui-accent, var(--ui-text-primary));
  outline-offset: 1px;
}

.hw-explain-affordance {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  color: var(--ui-text-secondary);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.hw-inspector-item-clickable:hover .hw-explain-affordance,
.hw-inspector-item-clickable:focus-visible .hw-explain-affordance,
.hw-explain-affordance-active {
  border-color: var(--ui-accent, var(--ui-text-primary));
  color: var(--ui-text-primary);
}

.hw-explain-drawer {
  margin-top: 6px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  border-left: 3px solid var(--ui-accent, var(--ui-stroke-secondary));
  background: var(--ui-surface-secondary);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hw-explain-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-explain-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.hw-explain-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hw-explain-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  font-size: 11.5px;
  color: var(--ui-text-secondary);
}

.hw-explain-timeline {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 420px;
  overflow-y: auto;
}

.hw-explain-event {
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.hw-explain-event-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.hw-explain-event-body {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.hw-explain-reason {
  color: var(--ui-text-secondary);
  word-break: break-word;
}

.hw-inspector-item-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  font-size: 11px;
  color: var(--ui-text-secondary);
}

.hw-inspector-pre {
  margin: 4px 0 0;
  padding: 10px;
  border-radius: 6px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
  color: var(--ui-text-primary);
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 11.5px;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 260px;
  overflow-y: auto;
}

.hw-error-list {
  margin: 4px 0 0;
  padding-left: 16px;
  color: var(--ui-red, var(--ui-text-primary));
  font-size: 11.5px;
}

.hw-docs-panel {
  background: var(--ui-surface-secondary);
  border: 1px solid var(--ui-stroke-secondary);
  border-radius: 12px;
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hw-docs-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.hw-docs-pre {
  margin: 0;
  padding: 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  color: var(--ui-text-primary);
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 420px;
  overflow-y: auto;
}

.hw-empty {
  padding: 28px 24px;
  border-radius: 12px;
  border: 1px dashed var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hw-empty-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-empty-body {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ui-text-secondary);
}

.hw-alert-box {
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.hw-char-count {
  font-size: 11px;
  color: var(--ui-text-quaternary);
  text-align: right;
}

.hw-health-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: 999px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
  color: var(--ui-text-secondary);
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
}

.hw-health-pill:hover {
  background: var(--ui-surface-secondary);
}

.hw-health-pill:focus-visible {
  outline: 2px solid var(--ui-accent, var(--ui-text-primary));
  outline-offset: 1px;
}

.hw-health-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--ui-text-quaternary);
  flex-shrink: 0;
}

.hw-health-pill-healthy {
  color: var(--ui-green, var(--ui-accent, var(--ui-text-secondary)));
  border-color: var(--ui-green, var(--ui-stroke-secondary));
}

.hw-health-pill-healthy .hw-health-dot {
  background: var(--ui-green, var(--ui-accent, var(--ui-text-secondary)));
}

.hw-health-pill-degraded {
  color: var(--ui-amber, var(--ui-yellow, var(--ui-text-primary)));
  border-color: var(--ui-amber, var(--ui-yellow, var(--ui-stroke-secondary)));
}

.hw-health-pill-degraded .hw-health-dot {
  background: var(--ui-amber, var(--ui-yellow, var(--ui-text-primary)));
}

.hw-health-pill-unhealthy {
  color: var(--ui-red, var(--ui-text-primary));
  border-color: var(--ui-red, var(--ui-stroke-secondary));
}

.hw-health-pill-unhealthy .hw-health-dot {
  background: var(--ui-red, var(--ui-text-primary));
}

.hw-health-chevron {
  font-size: 10px;
  opacity: 0.75;
}

.hw-health-drawer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
}

.hw-health-drawer-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hw-health-drawer-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--ui-text-primary);
}

.hw-health-check-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hw-health-check-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
  font-size: 12px;
}

.hw-health-check-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.hw-health-check-code {
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-health-check-msg {
  color: var(--ui-text-secondary);
  word-break: break-word;
}

.hw-backup-modal {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-background);
}

.hw-backup-modal-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.hw-backup-modal-title-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12.5px;
  color: var(--ui-text-primary);
}

.hw-backup-controls {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hw-backup-file-input {
  font-size: 12px;
  color: var(--ui-text-secondary);
}

.hw-backup-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.hw-backup-preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hw-backup-warnings {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hw-backup-warning-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid var(--ui-amber, var(--ui-yellow, var(--ui-stroke-secondary)));
  background: var(--ui-surface-secondary);
  font-size: 12px;
}

.hw-backup-warning-msg {
  color: var(--ui-text-primary);
  word-break: break-word;
}

.hw-backup-checkbox-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--ui-text-primary);
  cursor: pointer;
}

.hw-backup-diff-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid var(--ui-stroke-secondary);
  background: var(--ui-surface-secondary);
}

.hw-backup-diff-title {
  font-size: 12px;
  color: var(--ui-text-primary);
}

.hw-backup-diff-list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.hw-backup-diff-item {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
}

.hw-backup-diff-key {
  font-weight: 600;
  color: var(--ui-text-primary);
}

.hw-backup-diff-val {
  color: var(--ui-text-secondary);
  word-break: break-word;
}
`

function installStyles() {
  if (typeof document === 'undefined') {
    return () => undefined
  }
  const existing = document.getElementById(STYLE_ID)
  if (existing) {
    return () => undefined
  }
  const node = document.createElement('style')
  node.id = STYLE_ID
  node.textContent = CSS
  document.head.append(node)
  return () => node.remove()
}

// --- formatters.mjs ---

function errorMessage(err, fallback) {
  if (!err) {
    return fallback
  }
  if (typeof err === 'string') {
    return err
  }
  if (typeof err.message === 'string' && err.message.trim()) {
    return err.message
  }
  if (typeof err.detail === 'string' && err.detail.trim()) {
    return err.detail
  }
  return fallback
}

function normalizeSourceName(entry) {
  if (typeof entry === 'string') {
    return entry.trim().toLowerCase()
  }
  if (entry && typeof entry === 'object' && typeof entry.type === 'string') {
    return entry.type.trim().toLowerCase()
  }
  return ''
}

function normalizeSourceList(entries) {
  const seen = new Set()
  const out = []
  for (const entry of entries || []) {
    const name = normalizeSourceName(entry)
    if (name && !seen.has(name)) {
      seen.add(name)
      out.push(name)
    }
  }
  return out
}

function formatTimestamp(isoString) {
  if (!isoString) {
    return '—'
  }
  const parsed = new Date(isoString)
  if (Number.isNaN(parsed.getTime())) {
    return String(isoString)
  }
  return parsed.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatPollInterval(rawValue) {
  const sec = Number(rawValue)
  if (!Number.isFinite(sec) || sec < 0 || String(rawValue ?? '').trim() === '') {
    return 'custom'
  }
  if (sec === 0) {
    return '0s'
  }
  if (sec % 3600 === 0) {
    return `${sec / 3600}h`
  }
  if (sec % 60 === 0) {
    return `${sec / 60}m`
  }
  return `${sec}s`
}

function formatTimeUntil(isoString) {
  if (!isoString) {
    return null
  }
  const dueMs = new Date(isoString).getTime()
  if (!Number.isFinite(dueMs)) {
    return null
  }
  const diffSec = Math.round((dueMs - Date.now()) / 1000)
  if (diffSec <= 0) {
    return null
  }
  if (diffSec < 60) {
    return '<1m'
  }
  const mins = Math.floor(diffSec / 60)
  if (mins < 60) {
    return `${mins}m`
  }
  const hours = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hours < 24) {
    return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`
  }
  const days = Math.floor(hours / 24)
  const remHours = hours % 24
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`
}

function formatSourceError(errItem) {
  if (typeof errItem === 'string') {
    return errItem
  }
  if (errItem && typeof errItem === 'object') {
    const src = errItem.source ? String(errItem.source) : 'source'
    const msg = errItem.error ? String(errItem.error) : JSON.stringify(errItem)
    return `${src}: ${msg}`
  }
  return String(errItem)
}

function decisionVariant(decision) {
  const value = String(decision || '').toUpperCase()
  if (value === 'DELIVERED' || value === 'NOTIFIED') {
    return 'default'
  }
  if (
    value === 'DELIVERY_FAILED' ||
    value === 'OUTBOX_EXPIRED' ||
    value === 'TRIAGE_ERROR' ||
    value === 'ERROR' ||
    value === 'FAILED'
  ) {
    return 'destructive'
  }
  return 'secondary'
}

function itemStatusVariant(status) {
  const value = String(status || '').toLowerCase()
  if (value === 'changed' || value === 'remind_due') {
    return 'default'
  }
  if (value === 'historical_absorbed') {
    return 'outline'
  }
  return 'secondary'
}

function readSourceConfig(settings, name) {
  const configs = settings && typeof settings.source_configs === 'object' && settings.source_configs
    ? settings.source_configs
    : {}
  const cfg = configs[name]
  return cfg && typeof cfg === 'object' ? cfg : {}
}

function formatJsonObject(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return '{}'
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return '{}'
  }
}

function parseJsonObject(rawText, fieldLabel) {
  const trimmed = typeof rawText === 'string' ? rawText.trim() : ''
  if (!trimmed) {
    return { ok: true, value: {} }
  }
  try {
    const parsed = JSON.parse(trimmed)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return {
        ok: false,
        error: `${fieldLabel} must be a JSON object (for example {}).`,
      }
    }
    return { ok: true, value: parsed }
  } catch (err) {
    return {
      ok: false,
      error: `${fieldLabel} has invalid JSON: ${errorMessage(err, 'syntax error')}`,
    }
  }
}

function formatSummaryWindow(stats) {
  const total = Number(stats.total_runs || 0)
  const delivered = Number(stats.delivered || 0)
  const silent = Number(stats.silent || 0)
  const errors = Number(stats.errors || 0)
  const sourceErrors = Number(stats.source_error_runs || 0)
  const parts = [
    `${total} ${total === 1 ? 'run' : 'runs'}`,
    `${delivered} delivered`,
    `${silent} silent`,
    `${errors} ${errors === 1 ? 'error' : 'errors'}`,
  ]
  if (sourceErrors > 0) {
    parts.push(`${sourceErrors} source ${sourceErrors === 1 ? 'err' : 'errs'}`)
  }
  return parts.join(' · ')
}

function extractHostedConnectorAlias(cfg) {
  if (!cfg || typeof cfg !== 'object') {
    return ''
  }
  if (typeof cfg.connector_alias === 'string' && cfg.connector_alias.trim()) {
    return cfg.connector_alias.trim()
  }
  const extra = cfg.extra_params
  if (extra && typeof extra === 'object' && !Array.isArray(extra)) {
    if (typeof extra.connector_alias === 'string' && extra.connector_alias.trim()) {
      return extra.connector_alias.trim()
    }
  }
  return ''
}

function formatExtraParamsWithoutConnectorAlias(rawExtra) {
  if (!rawExtra || typeof rawExtra !== 'object' || Array.isArray(rawExtra)) {
    return formatJsonObject(rawExtra)
  }
  const cleaned = { ...rawExtra }
  delete cleaned.connector_alias
  return formatJsonObject(cleaned)
}

function buildRebindPrompt(routeId) {
  const safeId = String(routeId || '').trim() || 'personal'
  return `Re-bind my Waltz route "${safeId}" to this chat using waltz_bind with must_exist=true.`
}

function summarizeDeliveryHealth(deliveryHealth, routeId) {
  if (!deliveryHealth || typeof deliveryHealth !== 'object' || !deliveryHealth.warning) {
    return null
  }
  const awaitingVerification = Boolean(deliveryHealth.awaiting_verification)
  const failures = Number(deliveryHealth.consecutive_failures || 0)
  const expired = Number(deliveryHealth.expired_outbox_count || 0)
  const metaParts = []
  if (failures > 0) {
    metaParts.push(`${failures} consecutive ${failures === 1 ? 'failure' : 'failures'}`)
  }
  if (expired > 0) {
    metaParts.push(`${expired} expired ${expired === 1 ? 'delivery' : 'deliveries'}`)
  }
  if (deliveryHealth.last_error_at) {
    metaParts.push(`last error ${formatTimestamp(deliveryHealth.last_error_at)}`)
  }
  if (deliveryHealth.last_error) {
    metaParts.push(String(deliveryHealth.last_error))
  }
  const safeId = String(routeId || '').trim() || 'personal'
  const fallbackMessage = awaitingVerification
    ? `Route '${safeId}' was re-bound to a new channel and is waiting for its first successful delivery to clear this warning.`
    : `Deliveries to the bound channel for route '${safeId}' have repeatedly failed or expired. The channel may have been deleted, archived, or become unreachable.`
  return {
    awaitingVerification,
    badgeLabel: awaitingVerification ? 'Re-bound · Verifying' : 'Channel Unreachable',
    badgeVariant: awaitingVerification ? 'outline' : 'destructive',
    title: awaitingVerification
      ? 'Route re-bound - waiting for delivery verification'
      : 'Bound channel appears unreachable',
    message: deliveryHealth.warning_message || fallbackMessage,
    metaParts,
    prompt: buildRebindPrompt(safeId),
  }
}

function summarizeRouteHealth(health) {
  if (!health || typeof health !== 'object') {
    return null
  }
  const checks = Array.isArray(health.checks) ? health.checks : []
  const errorCount = checks.filter((item) => item && item.status === 'error').length
  const warningCount = checks.filter((item) => item && item.status === 'warning').length
  const failingCount = errorCount + warningCount
  const rawStatus = typeof health.status === 'string' ? health.status.toLowerCase() : ''
  const status =
    rawStatus === 'unhealthy' || rawStatus === 'degraded' || rawStatus === 'healthy'
      ? rawStatus
      : errorCount > 0
        ? 'unhealthy'
        : warningCount > 0
          ? 'degraded'
          : 'healthy'

  let pillLabel = 'Healthy'
  let toneClass = 'hw-health-pill-healthy'
  if (status === 'unhealthy') {
    pillLabel = `Unhealthy (${failingCount || 1})`
    toneClass = 'hw-health-pill-unhealthy'
  } else if (status === 'degraded') {
    pillLabel = `Degraded (${failingCount || 1})`
    toneClass = 'hw-health-pill-degraded'
  }

  return {
    status,
    summary: typeof health.summary === 'string' ? health.summary : '',
    checkedAt: health.checked_at || null,
    checks,
    errorCount,
    warningCount,
    failingCount,
    pillLabel,
    toneClass,
  }
}

function healthCheckVariant(status) {
  const value = String(status || '').toLowerCase()
  if (value === 'error') {
    return 'destructive'
  }
  if (value === 'warning') {
    return 'outline'
  }
  return 'secondary'
}

function formatTimersSummary(activeTimers) {
  if (!Array.isArray(activeTimers) || activeTimers.length === 0) {
    return '0 active'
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
  if (!soonestDueAt) {
    return `${activeTimers.length} active`
  }
  const until = formatTimeUntil(soonestDueAt)
  return until
    ? `${activeTimers.length} active · next in ${until}`
    : `${activeTimers.length} active · next due now`
}

// --- drafts.mjs ---

function emptyNewConnectorDraft() {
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

function normalizeCustomSourceDrafts(rawList) {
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

function normalizeRuleDrafts(rawList, maxItems, idPrefix) {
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

function normalizeAutoActionDrafts(rawList) {
  return normalizeRuleDrafts(rawList, MAX_AUTO_ACTIONS, 'aa')
}

function createEmptyAutoActionDraft() {
  const rand = Math.random().toString(36).slice(2, 6)
  return {
    id: `aa-${Date.now().toString(36)}-${rand}`,
    title: '',
    enabled: true,
    sources: [],
    instruction: '',
  }
}

function normalizeTriageRuleDrafts(rawList) {
  return normalizeRuleDrafts(rawList, MAX_TRIAGE_RULES, 'tr')
}

function createEmptyTriageRuleDraft() {
  const rand = Math.random().toString(36).slice(2, 6)
  return {
    id: `tr-${Date.now().toString(36)}-${rand}`,
    title: '',
    enabled: true,
    sources: [],
    instruction: '',
  }
}

function initialDraft(route) {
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

function normalizeModelOptions(raw) {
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

// --- components/CollapsibleSection.mjs ---

function CollapsibleSection({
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

// --- components/OperatorDocsPanel.mjs ---

function OperatorDocsPanel({ ctx, onClose }) {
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

// --- components/ItemExplainDrawer.mjs ---

function stripUntrustedExcerpt(value) {
  if (typeof value !== 'string') {
    return ''
  }
  return value
    .replace(/^<untrusted_external_excerpt>/, '')
    .replace(/<\/untrusted_external_excerpt>$/, '')
    .trim()
}

function renderIngestBody(event) {
  const itemStatus = stripUntrustedExcerpt(event.item_status)
  const isCollapsed = Boolean(event.collapsed && event.count > 1)
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      isCollapsed
        ? jsx(Badge, {
            variant: 'outline',
            children: `unchanged × ${event.count} polls`,
          })
        : jsx(Badge, {
            variant: itemStatusVariant(event.status),
            children: event.status || 'unknown',
          }),
      !isCollapsed
        ? event.snapshot_changed
          ? jsx(Badge, { variant: 'default', children: 'snapshot changed' })
          : jsx(Badge, { variant: 'outline', children: 'unchanged hash' })
        : null,
      itemStatus
        ? jsx(Badge, { variant: 'secondary', children: `status: ${itemStatus}` })
        : null,
      event.snapshot_hash
        ? jsx('code', { className: 'hw-mono', children: String(event.snapshot_hash) })
        : null,
    ],
  })
}

function renderTriageBody(event) {
  const rules = Array.isArray(event.matched_triage_rules) ? event.matched_triage_rules : null
  const remindList = Array.isArray(event.remind_before) ? event.remind_before : []
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      event.ran
        ? jsx(Badge, {
            variant: event.notify ? 'default' : 'secondary',
            children: event.notify ? 'notify' : event.notify === false ? 'silent' : 'error',
          })
        : jsx(Badge, {
            variant: 'outline',
            children: `skipped: ${event.skipped_reason || 'skipped'}`,
          }),
      event.mode ? jsx(Badge, { variant: 'outline', children: String(event.mode) }) : null,
      event.urgency ? jsx(Badge, { variant: 'secondary', children: String(event.urgency) }) : null,
      event.selected ? jsx(Badge, { variant: 'default', children: 'selected' }) : null,
      event.ran && rules === null
        ? jsx('span', { className: 'hw-hint', children: 'rules: not recorded' })
        : rules && rules.length > 0
          ? jsxs('span', {
              className: 'hw-hint',
              children: `rules: ${rules.map((r) => r.title || r.id).join(', ')}`,
            })
          : null,
      remindList.length > 0
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `remind_before: ${remindList.join(', ')}`,
          })
        : null,
      event.reason
        ? jsx('span', { className: 'hw-explain-reason', children: String(event.reason) })
        : null,
    ],
  })
}

function renderReminderBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, {
        variant: 'default',
        children: event.remind_before_triggered
          ? `remind_before (${event.remind_before_triggered})`
          : 'remind_due',
      }),
      typeof event.minutes_until_start === 'number'
        ? jsx('span', {
            className: 'hw-hint',
            children: `${event.minutes_until_start}m until start`,
          })
        : null,
    ],
  })
}

function renderDeliveryBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, {
        variant: decisionVariant(event.decision),
        children: event.decision || 'delivery',
      }),
      event.is_retry ? jsx(Badge, { variant: 'outline', children: 'outbox_retry' }) : null,
      event.outbox_id != null
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `outbox #${event.outbox_id}`,
          })
        : null,
      event.outbox_status
        ? jsx(Badge, { variant: 'outline', children: String(event.outbox_status) })
        : null,
      typeof event.attempts === 'number'
        ? jsx('span', { className: 'hw-hint', children: `attempts=${event.attempts}` })
        : null,
      event.last_error
        ? jsx('span', { className: 'hw-status-err', children: String(event.last_error) })
        : null,
    ],
  })
}

function renderTimerBody(event) {
  return jsxs('div', {
    className: 'hw-explain-event-body',
    children: [
      jsx(Badge, { variant: 'secondary', children: event.status || 'timer' }),
      jsx('span', { children: stripUntrustedExcerpt(event.title) || event.timer_id }),
      event.due_at
        ? jsx('span', { className: 'hw-hint', children: `Due: ${formatTimestamp(event.due_at)}` })
        : null,
    ],
  })
}

const EVENT_BODY_RENDERERS = {
  ingest: renderIngestBody,
  triage: renderTriageBody,
  reminder: renderReminderBody,
  delivery: renderDeliveryBody,
  timer: renderTimerBody,
}

function renderEventBody(event) {
  if (!event || typeof event !== 'object') {
    return null
  }
  const renderer = EVENT_BODY_RENDERERS[event.type]
  return renderer ? renderer(event) : null
}

function renderExplainState(itemState) {
  if (!itemState) {
    return null
  }
  const itemStatus = stripUntrustedExcerpt(itemState.status)
  return jsxs('div', {
    className: 'hw-explain-state',
    children: [
      jsx('span', {
        children: `Rev ${itemState.revision} (processed ${itemState.processed_revision}, notified ${itemState.notified_revision})`,
      }),
      jsx('span', {
        children: `First seen: ${formatTimestamp(itemState.first_seen_at)}`,
      }),
      jsx('span', {
        children: `Last seen: ${formatTimestamp(itemState.last_seen_at)}`,
      }),
      itemStatus ? jsx(Badge, { variant: 'outline', children: itemStatus }) : null,
      itemState.in_latest_poll === false
        ? jsx(Badge, { variant: 'outline', children: 'not in latest poll' })
        : null,
      Array.isArray(itemState.remind_before) && itemState.remind_before.length > 0
        ? jsx('code', {
            className: 'hw-mono hw-code-pill',
            children: `remind: ${itemState.remind_before.join(', ')}`,
          })
        : null,
    ],
  })
}

function renderTimelineEvents(timeline, runsScanned) {
  if (timeline.length === 0) {
    return jsx('span', {
      className: 'hw-hint',
      children: `No matching run events found across ${runsScanned || 0} scanned runs.`,
    })
  }
  return jsx('div', {
    className: 'hw-explain-timeline',
    children: timeline.map((ev, idx) => {
      const isCollapsed = Boolean(ev.collapsed && ev.count > 1)
      const runLabel =
        isCollapsed && ev.first_run_id != null && ev.last_run_id != null
          ? `run #${ev.first_run_id} → #${ev.last_run_id}`
          : ev.run_id != null
            ? `run #${ev.run_id}`
            : null
      const timeLabel =
        isCollapsed && ev.first_timestamp && ev.last_timestamp
          ? `${formatTimestamp(ev.first_timestamp)} – ${formatTimestamp(ev.last_timestamp)}`
          : ev.timestamp
            ? formatTimestamp(ev.timestamp)
            : null
      return jsxs(
        'div',
        {
          className: 'hw-explain-event',
          children: [
            jsxs('div', {
              className: 'hw-explain-event-head',
              children: [
                jsx(Badge, {
                  variant: 'outline',
                  children: ev.type || 'event',
                }),
                runLabel
                  ? jsx('code', {
                      className: 'hw-mono',
                      children: runLabel,
                    })
                  : null,
                ev.trigger
                  ? jsx('span', {
                      className: 'hw-hint',
                      children: String(ev.trigger),
                    })
                  : null,
                timeLabel
                  ? jsx('span', {
                      className: 'hw-hint',
                      children: timeLabel,
                    })
                  : null,
              ],
            }),
            renderEventBody(ev),
          ],
        },
        `ev-${ev.type || 'e'}-${ev.run_id || ev.timer_id || idx}-${idx}`
      )
    }),
  })
}

function renderExplainContent({ data, loading, error, onRetry, itemState, timeline }) {
  if (loading) {
    return jsx('span', { className: 'hw-hint', children: 'Loading item timeline…' })
  }
  if (error) {
    return jsxs('div', {
      className: 'hw-status-bar',
      children: [
        jsx('span', { className: 'hw-status-err', role: 'alert', children: error }),
        onRetry
          ? jsx(Button, {
              type: 'button',
              size: 'sm',
              variant: 'outline',
              onClick: onRetry,
              children: 'Retry',
            })
          : null,
      ],
    })
  }
  if (!data || data.found === false) {
    return jsx('span', {
      className: 'hw-hint',
      children: 'No durable state found for this item in inbox_events.',
    })
  }
  return jsxs('div', {
    className: 'hw-explain-body',
    children: [
      renderExplainState(itemState),
      renderTimelineEvents(timeline, data.runs_scanned),
      data.truncated
        ? jsx('span', {
            className: 'hw-hint',
            children: `Scanned latest ${data.runs_scanned} runs (older history truncated).`,
          })
        : null,
    ],
  })
}

function ItemExplainDrawer({
  source,
  itemId,
  title,
  data,
  loading,
  error,
  onClose,
  onRetry,
}) {
  const itemState = data && data.item && typeof data.item === 'object' ? data.item : null
  const timeline = data && Array.isArray(data.timeline) ? data.timeline : []
  const displayTitle =
    (itemState && stripUntrustedExcerpt(itemState.title)) || title || itemId || '(untitled)'

  return jsxs('div', {
    className: 'hw-explain-drawer',
    role: 'region',
    'aria-label': `Why timeline for ${itemId}`,
    children: [
      jsxs('div', {
        className: 'hw-explain-head',
        children: [
          jsxs('div', {
            className: 'hw-explain-title-group',
            children: [
              jsx('h5', { className: 'hw-inspector-title', children: 'Why Timeline' }),
              jsx(Badge, { variant: 'outline', children: source }),
              jsx('code', { className: 'hw-mono hw-code-pill', children: itemId }),
              jsx('span', { className: 'hw-inspector-item-title', children: displayTitle }),
            ],
          }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            onClick: onClose,
            children: 'Close',
          }),
        ],
      }),
      renderExplainContent({ data, loading, error, onRetry, itemState, timeline }),
    ],
  })
}

// --- components/RunInspectorPanel.mjs ---

function RunInspectorPanel({ detail, loading, error, onRetry, onExplainItem }) {
  const [showPayload, setShowPayload] = useState(false)
  const [selectedItem, setSelectedItem] = useState(null)
  const [explainData, setExplainData] = useState(null)
  const [explainLoading, setExplainLoading] = useState(false)
  const [explainError, setExplainError] = useState(null)
  const explainSeqRef = useRef(0)

  const clearItemExplain = () => {
    explainSeqRef.current += 1
    setSelectedItem(null)
    setExplainData(null)
    setExplainError(null)
    setExplainLoading(false)
  }

  const loadItemExplain = async (source, itemId, title) => {
    if (!onExplainItem || !source || !itemId) {
      return
    }
    const seq = ++explainSeqRef.current
    setSelectedItem({ source, itemId, title })
    setExplainData(null)
    setExplainLoading(true)
    setExplainError(null)
    try {
      const data = await onExplainItem(source, itemId)
      if (explainSeqRef.current !== seq) {
        return
      }
      setExplainData(data)
    } catch (err) {
      if (explainSeqRef.current !== seq) {
        return
      }
      setExplainData(null)
      setExplainError(errorMessage(err, 'Failed to load item timeline.'))
    } finally {
      if (explainSeqRef.current === seq) {
        setExplainLoading(false)
      }
    }
  }

  const handleItemClick = (item) => {
    if (!onExplainItem || !item || !item.source || !item.item_id) {
      return
    }
    if (
      selectedItem &&
      selectedItem.source === item.source &&
      selectedItem.itemId === item.item_id
    ) {
      clearItemExplain()
      return
    }
    void loadItemExplain(item.source, item.item_id, item.title || item.item_id)
  }

  if (loading) {
    return jsx('div', {
      className: 'hw-inspector',
      children: jsx('span', { className: 'hw-hint', children: 'Loading run trace…' }),
    })
  }

  if (error) {
    return jsxs('div', {
      className: 'hw-inspector',
      children: [
        jsxs('div', {
          className: 'hw-status-bar',
          children: [
            jsx('span', { className: 'hw-status-err', role: 'alert', children: error }),
            jsx(Button, {
              type: 'button',
              size: 'sm',
              variant: 'outline',
              onClick: onRetry,
              children: 'Retry',
            }),
          ],
        }),
      ],
    })
  }

  const trace = detail && detail.trace && typeof detail.trace === 'object' ? detail.trace : null
  const hasTrace = Boolean(trace && Object.keys(trace).length > 0)
  const sourceErrors = detail && Array.isArray(detail.source_errors) ? detail.source_errors : []

  if (!hasTrace) {
    return jsxs('div', {
      className: 'hw-inspector',
      children: [
        jsx('p', {
          className: 'hw-hint',
          children:
            'No trace details are available for this run (recorded before v0.3.1 or without trace capture).',
        }),
        sourceErrors.length > 0
          ? jsxs('div', {
              className: 'hw-inspector-block',
              children: [
                jsx('h4', { className: 'hw-inspector-title', children: 'Source Errors' }),
                jsx('ul', {
                  className: 'hw-error-list',
                  children: sourceErrors.map((errItem, idx) =>
                    jsx('li', { children: formatSourceError(errItem) }, `empty-err-${idx}`)
                  ),
                }),
              ],
            })
          : null,
      ],
    })
  }

  const triage = trace.triage && typeof trace.triage === 'object' ? trace.triage : {}
  const delivery = trace.delivery && typeof trace.delivery === 'object' ? trace.delivery : {}
  const items = Array.isArray(trace.items) ? trace.items : []
  const fetchedCount =
    typeof trace.fetched_count === 'number' ? trace.fetched_count : items.length
  const sourcesPolled = Array.isArray(trace.sources_polled) ? trace.sources_polled : []
  const dueTimers = Array.isArray(trace.due_timers) ? trace.due_timers : []
  const selectedIds = Array.isArray(triage.selected_item_ids) ? triage.selected_item_ids : []
  const remindBeforeMap =
    triage.remind_before &&
    typeof triage.remind_before === 'object' &&
    !Array.isArray(triage.remind_before)
      ? triage.remind_before
      : {}
  const remindBeforeEntries = Object.entries(remindBeforeMap).filter(
    ([, offsets]) => Array.isArray(offsets) && offsets.length > 0
  )

  return jsxs('div', {
    className: 'hw-inspector',
    children: [
      /* Decision & Triage */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', { className: 'hw-inspector-title', children: 'Decision & Triage' }),
              jsx(Badge, {
                variant: decisionVariant(detail.decision),
                children: detail.decision || 'unknown',
              }),
            ],
          }),
          triage.ran
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Triage: ' }),
                      'ran',
                    ],
                  }),
                  triage.mode
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Mode: ' }),
                          jsx(Badge, { variant: 'outline', children: String(triage.mode) }),
                        ],
                      })
                    : null,
                  triage.model
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Model: ' }),
                          jsx('code', {
                            className: 'hw-mono hw-code-pill',
                            children: String(triage.model),
                          }),
                        ],
                      })
                    : null,
                  triage.provider
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Provider: ' }),
                          jsx('code', {
                            className: 'hw-mono hw-code-pill',
                            children: String(triage.provider),
                          }),
                        ],
                      })
                    : null,
                  jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Notify: ' }),
                      triage.notify === null || triage.notify === undefined
                        ? 'error'
                        : triage.notify
                          ? 'true'
                          : 'false',
                    ],
                  }),
                  triage.urgency
                    ? jsxs('span', {
                        children: [
                          jsx('span', { className: 'hw-meta-label', children: 'Urgency: ' }),
                          jsx(Badge, { variant: 'secondary', children: String(triage.urgency) }),
                        ],
                      })
                    : null,
                ],
              })
            : jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', {
                    className: 'hw-meta-label',
                    children: 'Triage skipped:',
                  }),
                  jsx(Badge, {
                    variant: 'outline',
                    children: triage.skipped_reason || 'skipped',
                  }),
                ],
              }),
          triage.workspace_dir
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Workspace:' }),
                  jsx('code', {
                    className: 'hw-mono hw-code-pill',
                    children: String(triage.workspace_dir),
                  }),
                ],
              })
            : null,
          triage.reason
            ? jsxs('p', {
                className: 'hw-inspector-reason',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Reason: ' }),
                  String(triage.reason),
                ],
              })
            : null,
          selectedIds.length > 0
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Selected items:' }),
                  ...selectedIds.map((id, idx) =>
                    jsx(
                      'code',
                      { className: 'hw-mono hw-code-pill', children: String(id) },
                      `sel-${idx}-${id}`
                    )
                  ),
                ],
              })
            : null,
          remindBeforeEntries.length > 0
            ? jsxs('div', {
                className: 'hw-inspector-kv',
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Remind Before:' }),
                  ...remindBeforeEntries.map(([itemId, offsets], idx) =>
                    jsx(
                      'code',
                      {
                        className: 'hw-mono hw-code-pill',
                        children: `${itemId} → ${offsets.join(', ')}`,
                      },
                      `rb-${idx}-${itemId}`
                    )
                  ),
                ],
              })
            : null,
        ],
      }),

      /* Fetched Inbox Items */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Fetched Inbox Items (${fetchedCount})`,
              }),
              sourcesPolled.length > 0
                ? jsx('span', {
                    className: 'hw-hint',
                    children: `Sources: ${sourcesPolled.join(', ')}`,
                  })
                : null,
            ],
          }),
          items.length === 0
            ? jsx('span', { className: 'hw-hint', children: 'No Inbox items fetched during this run.' })
            : jsxs('div', {
                className: 'hw-inspector-items',
                children: [
                  ...items.map((item, idx) => {
                    const canExplain = Boolean(onExplainItem && item.source && item.item_id)
                    const isSelected = Boolean(
                      selectedItem &&
                        selectedItem.source === item.source &&
                        selectedItem.itemId === item.item_id
                    )
                    const itemClass = canExplain
                      ? isSelected
                        ? 'hw-inspector-item hw-inspector-item-clickable hw-inspector-item-selected'
                        : 'hw-inspector-item hw-inspector-item-clickable'
                      : 'hw-inspector-item'
                    return jsxs(
                      'div',
                      {
                        className: itemClass,
                        role: canExplain ? 'button' : undefined,
                        tabIndex: canExplain ? 0 : undefined,
                        'aria-expanded': canExplain ? isSelected : undefined,
                        title: canExplain ? 'Click to inspect item Why timeline' : undefined,
                        onClick: canExplain ? () => handleItemClick(item) : undefined,
                        onKeyDown: canExplain
                          ? (e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                handleItemClick(item)
                              }
                            }
                          : undefined,
                        children: [
                          jsxs('div', {
                            className: 'hw-inspector-item-main',
                            children: [
                              jsx(Badge, {
                                variant: itemStatusVariant(item.status),
                                children:
                                  item.status === 'remind_due' && item.remind_before_triggered
                                    ? `remind_due (${item.remind_before_triggered})`
                                    : item.status || 'unknown',
                              }),
                              jsx(Badge, {
                                variant: 'outline',
                                children: item.source || 'source',
                              }),
                              jsx('span', {
                                className: 'hw-inspector-item-title',
                                children: item.title || item.item_id || '(untitled)',
                              }),
                              item.unread === true
                                ? jsx(Badge, { variant: 'default', children: 'unread' })
                                : null,
                            ],
                          }),
                          jsxs('div', {
                            className: 'hw-inspector-item-meta',
                            children: [
                              item.timestamp
                                ? jsx('span', { children: formatTimestamp(item.timestamp) })
                                : null,
                              item.snapshot_hash
                                ? jsx('code', {
                                    className: 'hw-mono',
                                    children: String(item.snapshot_hash),
                                  })
                                : null,
                              canExplain
                                ? jsx('span', {
                                    className: isSelected
                                      ? 'hw-explain-affordance hw-explain-affordance-active'
                                      : 'hw-explain-affordance',
                                    'aria-hidden': 'true',
                                    children: isSelected ? 'Why ▾' : 'Why ▸',
                                  })
                                : null,
                            ],
                          }),
                        ],
                      },
                      `${item.source || 'src'}-${item.item_id || idx}-${idx}`
                    )
                  }),
                  selectedItem
                    ? jsx(ItemExplainDrawer, {
                        source: selectedItem.source,
                        itemId: selectedItem.itemId,
                        title: selectedItem.title,
                        data: explainData,
                        loading: explainLoading,
                        error: explainError,
                        onClose: clearItemExplain,
                        onRetry: () =>
                          void loadItemExplain(
                            selectedItem.source,
                            selectedItem.itemId,
                            selectedItem.title
                          ),
                      })
                    : null,
                  fetchedCount > items.length
                    ? jsx('span', {
                        className: 'hw-hint',
                        children: `Showing first ${items.length} of ${fetchedCount} fetched items.`,
                      })
                    : null,
                ],
              }),
        ],
      }),

      /* Due Timers (if non-empty) */
      dueTimers.length > 0
        ? jsxs('div', {
            className: 'hw-inspector-block',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Due Timers (${dueTimers.length})`,
              }),
              jsx('div', {
                className: 'hw-inspector-items',
                children: dueTimers.map((timer, idx) => {
                  const linked =
                    timer && timer.linked_item && typeof timer.linked_item === 'object'
                      ? timer.linked_item
                      : null
                  return jsxs(
                    'div',
                    {
                      className: 'hw-inspector-item',
                      children: [
                        jsx('span', {
                          className: 'hw-inspector-item-title',
                          children: timer.title || timer.id,
                        }),
                        jsxs('div', {
                          className: 'hw-inspector-item-meta',
                          children: [
                            jsx('span', { children: `Due: ${formatTimestamp(timer.due_at)}` }),
                            jsx('code', { className: 'hw-mono', children: String(timer.id) }),
                          ],
                        }),
                        linked && linked.source && linked.item_id
                          ? jsxs('div', {
                              className: 'hw-inspector-item-meta',
                              children: [
                                jsx('span', { children: `Item: ${linked.source}` }),
                                jsx('code', {
                                  className: 'hw-mono',
                                  children: String(linked.item_id),
                                }),
                                linked.title
                                  ? jsx('span', { children: String(linked.title) })
                                  : linked.found === false
                                    ? jsx('span', { children: 'Reference only' })
                                    : null,
                              ],
                            })
                          : null,
                      ],
                    },
                    `timer-${timer.id || idx}`
                  )
                }),
              }),
            ],
          })
        : null,

      /* Source Errors (if non-empty) */
      sourceErrors.length > 0
        ? jsxs('div', {
            className: 'hw-inspector-block',
            children: [
              jsx('h4', {
                className: 'hw-inspector-title',
                children: `Source Errors (${sourceErrors.length})`,
              }),
              jsx('ul', {
                className: 'hw-error-list',
                children: sourceErrors.map((errItem, idx) =>
                  jsx('li', { children: formatSourceError(errItem) }, `detail-err-${idx}`)
                ),
              }),
            ],
          })
        : null,

      /* Delivery */
      jsxs('div', {
        className: 'hw-inspector-block',
        children: [
          jsxs('div', {
            className: 'hw-inspector-head',
            children: [
              jsx('h4', { className: 'hw-inspector-title', children: 'Delivery' }),
              delivery.payload_preview
                ? jsx(Button, {
                    type: 'button',
                    size: 'sm',
                    variant: 'outline',
                    onClick: () => setShowPayload((prev) => !prev),
                    children: showPayload ? 'Hide Payload Preview' : 'Show Payload Preview',
                  })
                : null,
            ],
          }),
          jsxs('div', {
            className: 'hw-inspector-kv',
            children: [
              jsxs('span', {
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Attempted: ' }),
                  delivery.attempted ? 'yes' : 'no',
                ],
              }),
              jsxs('span', {
                children: [
                  jsx('span', { className: 'hw-meta-label', children: 'Delivered: ' }),
                  delivery.delivered ? 'yes' : 'no',
                ],
              }),
              delivery.digest_hash
                ? jsxs('span', {
                    children: [
                      jsx('span', { className: 'hw-meta-label', children: 'Digest: ' }),
                      jsx('code', {
                        className: 'hw-mono hw-code-pill',
                        children: String(delivery.digest_hash),
                      }),
                    ],
                  })
                : null,
            ],
          }),
          showPayload && delivery.payload_preview
            ? jsx('pre', {
                className: 'hw-inspector-pre',
                children: String(delivery.payload_preview),
              })
            : null,
        ],
      }),
    ],
  })
}

// --- components/route-card/ruleHelpers.mjs ---

function appendRuleDraft(list, maxCount, createEmpty) {
  if (list.length >= maxCount) {
    return list
  }
  return [...list, createEmpty()]
}

function patchRuleDraft(list, index, patch) {
  return list.map((item, idx) => (idx === index ? Object.assign({}, item, patch) : item))
}

function toggleRuleDraftSource(list, index, sourceName, checked) {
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

function removeRuleDraft(list, index) {
  return list.filter((_, idx) => idx !== index)
}

function validateRuleList(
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

function formatRuleListSummary(rules, fallbackPrefix) {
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

// --- components/route-card/settingsValidation.mjs ---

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

function validateGmailSourceConfig(draft) {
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

function validateGoogleCalendarSourceConfig(draft) {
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

function validateCustomSources(customSources) {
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

function validateGoogleTasksSourceConfig(draft) {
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

function validateLinearSourceConfig(draft) {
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

function validateNotionSourceConfig(draft) {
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

function validateNewConnectorDraft(newConnector, existingCustomSources) {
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

const HOSTED_CONNECTOR_SOURCES = Object.keys(HOSTED_SOURCE_VALIDATORS)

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

function buildRouteSettingsPayload(draft, route, availableSources) {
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

// --- components/route-card/RuleListSection.mjs ---

function RuleListSection({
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

// --- components/route-card/ScheduleDeliverySection.mjs ---

function ScheduleDeliverySection({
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

// --- components/route-card/CustomConnectorsSection.mjs ---

function CustomConnectorsSection({
  summary,
  open,
  onToggle,
  customSources,
  updateCustomSource,
  removeCustomSource,
  newConnector,
  setNewConnector,
  connectorFeedback,
  setConnectorFeedback,
  handleAddConnectorSource,
}) {
  return jsxs(CollapsibleSection, {
    title: 'Custom Connectors',
    summary,
    open,
    onToggle,
    nested: true,
    children: [
      jsx('span', {
        className: 'hw-hint',
        children:
          'Poll additional read-only Hermes connector tools (LIST, GET, FETCH, SEARCH, QUERY, READ). Write/mutation tools are rejected. Click Save Settings to persist changes.',
      }),
      customSources.length === 0
        ? jsx('p', {
            className: 'hw-hint',
            children: 'No custom connectors configured for this route.',
          })
        : jsx('div', {
            className: 'hw-connector-list',
            children: customSources.map((src, idx) => {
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
                              onChange: (e) => updateCustomSource(idx, { name: e.target.value }),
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
                              onChange: (e) => updateCustomSource(idx, { tool: e.target.value }),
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
                          onChange: (e) => updateCustomSource(idx, { paramsText: e.target.value }),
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
                      connectorFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                    children: connectorFeedback.text,
                  })
                : null,
            ],
          }),
        ],
      }),
    ],
  })
}

// --- components/route-card/JsonObjectField.mjs ---

function JsonObjectField({
  label,
  value,
  onChange,
  placeholder = '{}',
  validationLabel,
  ariaLabel,
  rows = 2,
}) {
  const check = parseJsonObject(String(value ?? ''), validationLabel)
  const textareaProps = {
    rows,
    className: 'hw-json-textarea',
    placeholder,
    value,
    onChange,
  }
  if (ariaLabel) {
    textareaProps['aria-label'] = ariaLabel
  }

  return jsxs('label', {
    className: 'hw-field',
    children: [
      jsx('span', { className: 'hw-label', children: label }),
      jsx(Textarea, textareaProps),
      check.ok
        ? null
        : jsx('span', {
            className: 'hw-status-err',
            role: 'alert',
            children: check.error,
          }),
    ],
  })
}

// --- components/route-card/sources/HostedConnectorFooter.mjs ---

function HostedConnectorFooter({
  routeId,
  sourceLabel,
  aliasValue,
  aliasPinned,
  onAliasChange,
  extraParamsValue,
  extraParamsPlaceholder = '{}',
  onExtraParamsChange,
}) {
  return jsxs(Fragment, {
    children: [
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', {
            className: 'hw-label',
            children: aliasPinned
              ? 'connector_alias (pinned to this route)'
              : 'connector_alias (optional)',
          }),
          jsx(Input, {
            type: 'text',
            placeholder: 'default account',
            value: aliasValue,
            disabled: Boolean(aliasPinned),
            onChange: onAliasChange,
            'aria-label': `${sourceLabel} connector_alias for ${routeId}`,
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'extra_params (JSON)',
        placeholder: extraParamsPlaceholder,
        value: extraParamsValue,
        onChange: onExtraParamsChange,
        validationLabel: `${sourceLabel} extra_params`,
        ariaLabel: `${sourceLabel} extra_params JSON for ${routeId}`,
      }),
    ],
  })
}

// --- components/route-card/sources/GoogleCalendarSourceSubpanel.mjs ---

function GoogleCalendarSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
                onChange: (e) => updateDraft({ gcalCalendarId: e.target.value }),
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
                onChange: (e) => updateDraft({ gcalLookaheadHours: e.target.value }),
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
                onChange: (e) => updateDraft({ gcalMaxResults: e.target.value }),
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
                onChange: (e) => updateDraft({ gcalOrderBy: e.target.value }),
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
                onChange: (e) => updateDraft({ gcalMaxRefetchPerPoll: e.target.value }),
                'aria-label': `Google Calendar max_refetch_per_poll for ${routeId}`,
              }),
            ],
          }),
        ],
      }),
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Google Calendar',
        aliasValue: draft.gcalConnectorAlias,
        aliasPinned: draft.gcalConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ gcalConnectorAlias: e.target.value }),
        extraParamsValue: draft.gcalExtraParams,
        extraParamsPlaceholder: '{"showDeleted": false}',
        onExtraParamsChange: (e) => updateDraft({ gcalExtraParams: e.target.value }),
      }),
    ],
  })
}

// --- components/route-card/sources/GmailSourceSubpanel.mjs ---

function GmailSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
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
                onChange: (e) => updateDraft({ gmailMaxResults: e.target.value }),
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
                onChange: (e) => updateDraft({ gmailMaxRefetchPerPoll: e.target.value }),
                'aria-label': `Gmail max_refetch_per_poll for ${routeId}`,
              }),
            ],
          }),
        ],
      }),
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Gmail',
        aliasValue: draft.gmailConnectorAlias,
        aliasPinned: draft.gmailConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ gmailConnectorAlias: e.target.value }),
        extraParamsValue: draft.gmailExtraParams,
        extraParamsPlaceholder: '{"include_spam_trash": false}',
        onExtraParamsChange: (e) => updateDraft({ gmailExtraParams: e.target.value }),
      }),
    ],
  })
}

// --- components/route-card/sources/GoogleTasksSourceSubpanel.mjs ---

function GoogleTasksSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
    className: 'hw-subpanel',
    children: [
      jsx('h4', {
        className: 'hw-subpanel-title',
        children: 'googletasks config',
      }),
      jsxs('div', {
        className: 'hw-field-grid-2',
        children: [
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'show_completed' }),
              jsxs('span', {
                className: 'hw-checkbox-row',
                children: [
                  jsx(Checkbox, {
                    checked: Boolean(draft.gtShowCompleted),
                    onCheckedChange: (val) =>
                      updateDraft({ gtShowCompleted: Boolean(val) }),
                    'aria-label': `Google Tasks show_completed for ${routeId}`,
                  }),
                  jsx('span', { children: 'Include completed tasks' }),
                ],
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'show_assigned' }),
              jsxs('span', {
                className: 'hw-checkbox-row',
                children: [
                  jsx(Checkbox, {
                    checked: Boolean(draft.gtShowAssigned),
                    onCheckedChange: (val) =>
                      updateDraft({ gtShowAssigned: Boolean(val) }),
                    'aria-label': `Google Tasks show_assigned for ${routeId}`,
                  }),
                  jsx('span', { children: 'Include assigned tasks' }),
                ],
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
              jsx('span', { className: 'hw-label', children: 'due_lookahead_days' }),
              jsx(Input, {
                type: 'number',
                min: 1,
                max: 365,
                step: 1,
                placeholder: 'optional (omits undated tasks when set)',
                value: draft.gtDueLookaheadDays,
                onChange: (e) => updateDraft({ gtDueLookaheadDays: e.target.value }),
                'aria-label': `Google Tasks due_lookahead_days for ${routeId}`,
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
                value: draft.gtMaxResults,
                onChange: (e) => updateDraft({ gtMaxResults: e.target.value }),
                'aria-label': `Google Tasks max_results for ${routeId}`,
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
            children: 'tasklist_filter (comma or newline separated)',
          }),
          jsx(Textarea, {
            rows: 2,
            placeholder: 'Work\nPersonal (leave empty for all lists)',
            value: draft.gtTasklistFilter,
            onChange: (e) => updateDraft({ gtTasklistFilter: e.target.value }),
            'aria-label': `Google Tasks tasklist_filter for ${routeId}`,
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
                    checked: Boolean(draft.gtTrackVanished),
                    onCheckedChange: (val) =>
                      updateDraft({ gtTrackVanished: Boolean(val) }),
                    'aria-label': `Google Tasks track_vanished for ${routeId}`,
                  }),
                  jsx('span', { children: 'Refetch completed or deleted tasks' }),
                ],
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
              jsx(Input, {
                type: 'number',
                min: 1,
                max: 50,
                step: 1,
                value: draft.gtMaxRefetchPerPoll,
                onChange: (e) => updateDraft({ gtMaxRefetchPerPoll: e.target.value }),
                'aria-label': `Google Tasks max_refetch_per_poll for ${routeId}`,
              }),
            ],
          }),
        ],
      }),
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Google Tasks',
        aliasValue: draft.gtConnectorAlias,
        aliasPinned: draft.gtConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ gtConnectorAlias: e.target.value }),
        extraParamsValue: draft.gtExtraParams,
        extraParamsPlaceholder: '{}',
        onExtraParamsChange: (e) => updateDraft({ gtExtraParams: e.target.value }),
      }),
    ],
  })
}

// --- components/route-card/sources/LinearSourceSubpanel.mjs ---

function LinearSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
    className: 'hw-subpanel',
    children: [
      jsx('h4', {
        className: 'hw-subpanel-title',
        children: 'linear config',
      }),
      jsxs('div', {
        className: 'hw-field-grid-3',
        children: [
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'assignee_id' }),
              jsx(Input, {
                type: 'text',
                placeholder: 'me (empty for all)',
                value: draft.linearAssigneeId,
                onChange: (e) => updateDraft({ linearAssigneeId: e.target.value }),
                'aria-label': `Linear assignee_id for ${routeId}`,
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'project_id' }),
              jsx(Input, {
                type: 'text',
                placeholder: 'optional project UUID',
                value: draft.linearProjectId,
                onChange: (e) => updateDraft({ linearProjectId: e.target.value }),
                'aria-label': `Linear project_id for ${routeId}`,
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
                value: draft.linearMaxResults,
                onChange: (e) => updateDraft({ linearMaxResults: e.target.value }),
                'aria-label': `Linear max_results for ${routeId}`,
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
              jsx('span', { className: 'hw-label', children: 'exclude_completed' }),
              jsxs('span', {
                className: 'hw-checkbox-row',
                children: [
                  jsx(Checkbox, {
                    checked: Boolean(draft.linearExcludeCompleted),
                    onCheckedChange: (val) =>
                      updateDraft({ linearExcludeCompleted: Boolean(val) }),
                    'aria-label': `Linear exclude_completed for ${routeId}`,
                  }),
                  jsx('span', { children: 'Skip completed/canceled' }),
                ],
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'track_vanished' }),
              jsxs('span', {
                className: 'hw-checkbox-row',
                children: [
                  jsx(Checkbox, {
                    checked: Boolean(draft.linearTrackVanished),
                    onCheckedChange: (val) =>
                      updateDraft({ linearTrackVanished: Boolean(val) }),
                    'aria-label': `Linear track_vanished for ${routeId}`,
                  }),
                  jsx('span', { children: 'Refetch vanished issues' }),
                ],
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
              jsx(Input, {
                type: 'number',
                min: 1,
                max: 50,
                step: 1,
                value: draft.linearMaxRefetchPerPoll,
                onChange: (e) => updateDraft({ linearMaxRefetchPerPoll: e.target.value }),
                'aria-label': `Linear max_refetch_per_poll for ${routeId}`,
              }),
            ],
          }),
        ],
      }),
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Linear',
        aliasValue: draft.linearConnectorAlias,
        aliasPinned: draft.linearConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ linearConnectorAlias: e.target.value }),
        extraParamsValue: draft.linearExtraParams,
        extraParamsPlaceholder: '{}',
        onExtraParamsChange: (e) => updateDraft({ linearExtraParams: e.target.value }),
      }),
    ],
  })
}

// --- components/route-card/sources/NotionSourceSubpanel.mjs ---

function NotionSourceSubpanel({ routeId, draft, updateDraft }) {
  return jsxs('div', {
    className: 'hw-subpanel',
    children: [
      jsx('h4', {
        className: 'hw-subpanel-title',
        children: 'notion config',
      }),
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', {
            className: 'hw-label',
            children: 'database_ids (required, one UUID or Notion URL per line)',
          }),
          jsx(Textarea, {
            rows: 2,
            placeholder: 'https://www.notion.so/workspace/Tasks-260beeb057b480dfacc9c3620f730dee',
            value: draft.notionDatabaseIds,
            onChange: (e) => updateDraft({ notionDatabaseIds: e.target.value }),
            'aria-label': `Notion database_ids for ${routeId}`,
          }),
        ],
      }),
      jsxs('div', {
        className: 'hw-field-grid-3',
        children: [
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'sort_timestamp' }),
              jsxs('select', {
                className: 'hw-select',
                value: draft.notionSortTimestamp,
                onChange: (e) => updateDraft({ notionSortTimestamp: e.target.value }),
                'aria-label': `Notion sort_timestamp for ${routeId}`,
                children: [
                  jsx('option', { value: 'last_edited_time', children: 'last_edited_time' }),
                  jsx('option', { value: 'created_time', children: 'created_time' }),
                ],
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
                value: draft.notionMaxResults,
                onChange: (e) => updateDraft({ notionMaxResults: e.target.value }),
                'aria-label': `Notion max_results for ${routeId}`,
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'max_refetch_per_poll' }),
              jsx(Input, {
                type: 'number',
                min: 1,
                max: 50,
                step: 1,
                value: draft.notionMaxRefetchPerPoll,
                onChange: (e) => updateDraft({ notionMaxRefetchPerPoll: e.target.value }),
                'aria-label': `Notion max_refetch_per_poll for ${routeId}`,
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
              jsx('span', { className: 'hw-label', children: 'title_property' }),
              jsx(Input, {
                type: 'text',
                placeholder: 'auto-detect title',
                value: draft.notionTitleProperty,
                onChange: (e) => updateDraft({ notionTitleProperty: e.target.value }),
                'aria-label': `Notion title_property for ${routeId}`,
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'status_property' }),
              jsx(Input, {
                type: 'text',
                placeholder: 'e.g. Status',
                value: draft.notionStatusProperty,
                onChange: (e) => updateDraft({ notionStatusProperty: e.target.value }),
                'aria-label': `Notion status_property for ${routeId}`,
              }),
            ],
          }),
          jsxs('label', {
            className: 'hw-field',
            children: [
              jsx('span', { className: 'hw-label', children: 'due_property' }),
              jsx(Input, {
                type: 'text',
                placeholder: 'e.g. Due Date',
                value: draft.notionDueProperty,
                onChange: (e) => updateDraft({ notionDueProperty: e.target.value }),
                'aria-label': `Notion due_property for ${routeId}`,
              }),
            ],
          }),
        ],
      }),
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', { className: 'hw-label', children: 'track_vanished' }),
          jsxs('span', {
            className: 'hw-checkbox-row',
            children: [
              jsx(Checkbox, {
                checked: Boolean(draft.notionTrackVanished),
                onCheckedChange: (val) =>
                  updateDraft({ notionTrackVanished: Boolean(val) }),
                'aria-label': `Notion track_vanished for ${routeId}`,
              }),
              jsx('span', { children: 'Refetch rows that leave the query window' }),
            ],
          }),
        ],
      }),
      jsx(JsonObjectField, {
        label: 'filter (optional JSON)',
        placeholder: '{"property": "Status", "status": {"does_not_equal": "Done"}}',
        value: draft.notionFilter,
        onChange: (e) => updateDraft({ notionFilter: e.target.value }),
        validationLabel: 'Notion filter',
        ariaLabel: `Notion filter JSON for ${routeId}`,
      }),
      jsx(JsonObjectField, {
        label: 'lifecycle_map (optional JSON)',
        placeholder: '{"Done": "completed", "Won\'t Do": "cancelled"}',
        value: draft.notionLifecycleMap,
        onChange: (e) => updateDraft({ notionLifecycleMap: e.target.value }),
        validationLabel: 'Notion lifecycle_map',
        ariaLabel: `Notion lifecycle_map JSON for ${routeId}`,
      }),
      jsx(HostedConnectorFooter, {
        routeId,
        sourceLabel: 'Notion',
        aliasValue: draft.notionConnectorAlias,
        aliasPinned: draft.notionConnectorAliasPinned,
        onAliasChange: (e) => updateDraft({ notionConnectorAlias: e.target.value }),
        extraParamsValue: draft.notionExtraParams,
        extraParamsPlaceholder: '{}',
        onExtraParamsChange: (e) => updateDraft({ notionExtraParams: e.target.value }),
      }),
    ],
  })
}

// --- components/route-card/SourceConfigSection.mjs ---

function SourceConfigSection({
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
}) {
  const gcalEnabled = draft.sources.includes('googlecalendar')
  const gmailEnabled = draft.sources.includes('gmail')
  const gtEnabled = draft.sources.includes('googletasks')
  const linearEnabled = draft.sources.includes('linear')
  const notionEnabled = draft.sources.includes('notion')

  return jsxs(CollapsibleSection, {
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

      gcalEnabled ? jsx(GoogleCalendarSourceSubpanel, { routeId, draft, updateDraft }) : null,
      gmailEnabled ? jsx(GmailSourceSubpanel, { routeId, draft, updateDraft }) : null,
      gtEnabled ? jsx(GoogleTasksSourceSubpanel, { routeId, draft, updateDraft }) : null,
      linearEnabled ? jsx(LinearSourceSubpanel, { routeId, draft, updateDraft }) : null,
      notionEnabled ? jsx(NotionSourceSubpanel, { routeId, draft, updateDraft }) : null,

      jsx(CustomConnectorsSection, {
        summary: customConnectorsSummary,
        open: sectionsOpen.customConnectors,
        onToggle: () => toggleSection('customConnectors'),
        customSources: draft.customSources,
        updateCustomSource,
        removeCustomSource,
        newConnector,
        setNewConnector,
        connectorFeedback,
        setConnectorFeedback,
        handleAddConnectorSource,
      }),
    ],
  })
}

// --- components/route-card/RouteBackupModal.mjs ---

function buildBackupFilename(routeId, now = new Date()) {
  const safeId =
    String(routeId || 'route')
      .trim()
      .replace(/[^a-zA-Z0-9._-]+/g, '-') || 'route'
  const dateObj = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date()
  const ymd = dateObj.toISOString().slice(0, 10).replace(/-/g, '')
  return `waltz-${safeId}-config-${ymd}.json`
}

function formatBackupPayload(bundle) {
  return `${JSON.stringify(bundle, null, 2)}\n`
}

function triggerJsonDownload(filename, content) {
  if (typeof document === 'undefined' || typeof URL === 'undefined' || typeof Blob === 'undefined') {
    return
  }
  const blob = new Blob([content], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

async function exportRouteBackupJson(ctx, routeId) {
  const bundle = await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/export')
  const filename = buildBackupFilename(routeId)
  triggerJsonDownload(filename, formatBackupPayload(bundle))
  return { filename, bundle }
}

function hasWorkspaceDirMismatch(warnings) {
  return Array.isArray(warnings) && warnings.some((w) => w && w.code === 'WORKSPACE_DIR_MISMATCH')
}

function formatScalarValue(value) {
  if (value === null || value === undefined || value === '') {
    return '(empty)'
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

function summarizeDiffLines(diff) {
  if (!diff || typeof diff !== 'object') {
    return []
  }
  const lines = []
  const sources = diff.sources || {}
  if (Array.isArray(sources.added) && sources.added.length > 0) {
    lines.push({ label: 'Sources added', detail: sources.added.join(', ') })
  }
  if (Array.isArray(sources.removed) && sources.removed.length > 0) {
    lines.push({ label: 'Sources removed', detail: sources.removed.join(', ') })
  }

  for (const [key, title] of [
    ['triage_rules', 'Triage rules'],
    ['auto_actions', 'Auto actions'],
  ]) {
    const section = diff[key]
    if (!section || typeof section !== 'object') {
      continue
    }
    const parts = []
    if (Array.isArray(section.added) && section.added.length > 0) {
      parts.push(`+${section.added.length} (${section.added.map((r) => r.title || r.id).join(', ')})`)
    }
    if (Array.isArray(section.modified) && section.modified.length > 0) {
      parts.push(
        `~${section.modified.length} (${section.modified.map((r) => r.title || r.id).join(', ')})`
      )
    }
    if (Array.isArray(section.removed) && section.removed.length > 0) {
      parts.push(
        `-${section.removed.length} (${section.removed.map((r) => r.title || r.id).join(', ')})`
      )
    }
    if (parts.length > 0) {
      lines.push({ label: title, detail: parts.join(' · ') })
    }
  }

  const custom = diff.custom_sources || {}
  const customParts = []
  if (Array.isArray(custom.added) && custom.added.length > 0) {
    customParts.push(`+${custom.added.join(', ')}`)
  }
  if (Array.isArray(custom.modified) && custom.modified.length > 0) {
    customParts.push(`~${custom.modified.join(', ')}`)
  }
  if (Array.isArray(custom.removed) && custom.removed.length > 0) {
    customParts.push(`-${custom.removed.join(', ')}`)
  }
  if (customParts.length > 0) {
    lines.push({ label: 'Custom sources', detail: customParts.join(' · ') })
  }

  const scalars = diff.scalar_changes || {}
  for (const field of Object.keys(scalars)) {
    const change = scalars[field]
    if (!change || typeof change !== 'object') {
      continue
    }
    if (change.changed === true && typeof change.before_chars === 'number') {
      lines.push({
        label: field,
        detail: `${change.before_chars} → ${change.after_chars} chars`,
      })
    } else {
      lines.push({
        label: field,
        detail: `${formatScalarValue(change.before)} → ${formatScalarValue(change.after)}`,
      })
    }
  }
  return lines
}

function BackupPreviewView({ preview, applyWorkspaceDir, onToggleWorkspaceDir, loading }) {
  if (!preview || typeof preview !== 'object') {
    return null
  }
  const warnings = Array.isArray(preview.warnings) ? preview.warnings : []
  const showWorkspaceToggle = hasWorkspaceDirMismatch(warnings) || Boolean(applyWorkspaceDir)
  const diffLines = summarizeDiffLines(preview.diff)
  const changedFields =
    preview.diff && Array.isArray(preview.diff.changed_fields)
      ? preview.diff.changed_fields.filter(Boolean)
      : []

  return jsxs('div', {
    className: 'hw-backup-preview',
    children: [
      warnings.length > 0
        ? jsx('div', {
            className: 'hw-backup-warnings',
            role: 'status',
            children: warnings.map((warn, idx) =>
              jsxs(
                'div',
                {
                  className: 'hw-backup-warning-row',
                  children: [
                    jsx(Badge, { variant: 'outline', children: warn.code || 'WARNING' }),
                    jsx('span', { className: 'hw-backup-warning-msg', children: warn.message }),
                  ],
                },
                `${warn.code || 'warn'}-${idx}`
              )
            ),
          })
        : null,
      showWorkspaceToggle
        ? jsxs('label', {
            className: 'hw-backup-checkbox-row',
            children: [
              jsx(Checkbox, {
                checked: Boolean(applyWorkspaceDir),
                disabled: loading,
                onCheckedChange: (checked) => onToggleWorkspaceDir(Boolean(checked)),
              }),
              jsx('span', {
                children: 'Overwrite local workspace_dir with backup value',
              }),
            ],
          })
        : null,
      jsxs('div', {
        className: 'hw-backup-diff-box',
        children: [
          jsx('strong', {
            className: 'hw-backup-diff-title',
            children: preview.has_changes ? 'Planned Changes' : 'No Changes Detected',
          }),
          !preview.has_changes
            ? jsx('p', {
                className: 'hw-hint',
                children: 'Backup matches the current route configuration.',
              })
            : diffLines.length === 0
              ? jsx('p', {
                  className: 'hw-hint',
                  children:
                    changedFields.length > 0
                      ? `Order/structure updated in: ${changedFields.join(', ')}`
                      : 'Configuration order or structure updated.',
                })
              : jsx('ul', {
                  className: 'hw-backup-diff-list',
                  children: diffLines.map((line) =>
                    jsxs(
                      'li',
                      {
                        className: 'hw-backup-diff-item',
                        children: [
                          jsx('code', { className: 'hw-mono hw-backup-diff-key', children: line.label }),
                          jsx('span', { className: 'hw-backup-diff-val', children: line.detail }),
                        ],
                      },
                      line.label
                    )
                  ),
                }),
        ],
      }),
    ],
  })
}

function useRouteBackupState({ ctx, routeId, onApplied, onClose }) {
  const [rawJson, setRawJson] = useState('')
  const [parsedBundle, setParsedBundle] = useState(null)
  const [parseError, setParseError] = useState(null)
  const [preview, setPreview] = useState(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState(null)
  const [applyWorkspaceDir, setApplyWorkspaceDir] = useState(false)
  const [applying, setApplying] = useState(false)
  const [applyError, setApplyError] = useState(null)

  const runPreview = useCallback(
    async (bundleObj, overwriteWs) => {
      setPreviewLoading(true)
      setPreviewError(null)
      setApplyError(null)
      try {
        const res = await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/import/preview', {
          method: 'POST',
          body: {
            bundle: bundleObj,
            apply_workspace_dir: Boolean(overwriteWs),
          },
        })
        setPreview(res)
      } catch (err) {
        setPreview(null)
        setPreviewError(errorMessage(err, 'Backup validation failed.'))
      } finally {
        setPreviewLoading(false)
      }
    },
    [ctx, routeId]
  )

  const parseAndPreview = useCallback(
    (text, overwriteWs) => {
      setParseError(null)
      setPreviewError(null)
      setApplyError(null)
      const trimmed = String(text || '').trim()
      if (!trimmed) {
        setParsedBundle(null)
        setPreview(null)
        setParseError('Select a .json backup file or paste backup JSON first.')
        return
      }
      let parsed
      try {
        parsed = JSON.parse(trimmed)
      } catch (err) {
        setParsedBundle(null)
        setPreview(null)
        setParseError(`Invalid JSON: ${errorMessage(err, 'parse error')}`)
        return
      }
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        setParsedBundle(null)
        setPreview(null)
        setParseError('Backup JSON must be an object.')
        return
      }
      setParsedBundle(parsed)
      void runPreview(parsed, overwriteWs)
    },
    [runPreview]
  )

  const handleFileChange = async (event) => {
    const file = event && event.target && event.target.files ? event.target.files[0] : null
    if (!file) {
      return
    }
    try {
      const text = await file.text()
      setRawJson(text)
      setApplyWorkspaceDir(false)
      parseAndPreview(text, false)
    } catch (err) {
      setParseError(errorMessage(err, 'Failed to read selected file.'))
    }
  }

  const handleJsonChange = (nextText) => {
    setRawJson(nextText)
    setParseError(null)
    setPreviewError(null)
    setApplyError(null)
    setApplyWorkspaceDir(false)
    setPreview(null)
  }

  const handleToggleWorkspaceDir = (nextChecked) => {
    setApplyWorkspaceDir(nextChecked)
    if (parsedBundle) {
      void runPreview(parsedBundle, nextChecked)
    }
  }

  const handleApply = async () => {
    if (!parsedBundle || !preview) {
      return
    }
    setApplying(true)
    setApplyError(null)
    try {
      const res = await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/import', {
        method: 'POST',
        body: {
          bundle: parsedBundle,
          apply_workspace_dir: applyWorkspaceDir,
        },
      })
      if (typeof onApplied === 'function') {
        await onApplied(res && res.route ? res.route : null)
      }
      if (typeof onClose === 'function') {
        onClose()
      }
    } catch (err) {
      setApplyError(errorMessage(err, 'Failed to apply backup.'))
    } finally {
      setApplying(false)
    }
  }

  const activeError = parseError || previewError || applyError
  const canApply =
    Boolean(parsedBundle) &&
    Boolean(preview) &&
    !parseError &&
    !previewError &&
    !previewLoading &&
    !applying

  return {
    rawJson,
    preview,
    previewLoading,
    applyWorkspaceDir,
    applying,
    activeError,
    canApply,
    parseAndPreview,
    handleFileChange,
    handleJsonChange,
    handleToggleWorkspaceDir,
    handleApply,
  }
}

function RouteBackupModalHeader({ routeId, applying, onClose }) {
  return jsxs('div', {
    className: 'hw-backup-modal-head',
    children: [
      jsxs('div', {
        className: 'hw-backup-modal-title-group',
        children: [
          jsx('strong', { children: `Import Configuration Backup (${routeId})` }),
          jsx('span', {
            className: 'hw-hint',
            children: 'Channel binding, timers, runs, and tracked events are preserved.',
          }),
        ],
      }),
      jsx(Button, {
        type: 'button',
        size: 'sm',
        variant: 'outline',
        disabled: applying,
        onClick: onClose,
        children: 'Close',
      }),
    ],
  })
}

function RouteBackupControls({
  routeId,
  rawJson,
  previewLoading,
  applying,
  canApply,
  onFileChange,
  onJsonChange,
  onPreview,
  onApply,
}) {
  return jsxs('div', {
    className: 'hw-backup-controls',
    children: [
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', { className: 'hw-label', children: 'Load .json backup file' }),
          jsx('input', {
            type: 'file',
            accept: '.json,application/json',
            className: 'hw-backup-file-input',
            disabled: previewLoading || applying,
            onChange: (e) => void onFileChange(e),
            'aria-label': `Select JSON backup file for ${routeId}`,
          }),
        ],
      }),
      jsxs('label', {
        className: 'hw-field',
        children: [
          jsx('span', { className: 'hw-label', children: 'Or paste backup JSON' }),
          jsx(Textarea, {
            rows: 5,
            value: rawJson,
            disabled: applying,
            placeholder: '{"schema_version": 1, "config": { ... }}',
            onChange: (e) => onJsonChange(e.target.value),
            'aria-label': `Paste backup JSON for ${routeId}`,
          }),
        ],
      }),
      jsxs('div', {
        className: 'hw-backup-actions',
        children: [
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            disabled: previewLoading || applying || !rawJson.trim(),
            onClick: onPreview,
            children: previewLoading ? 'Validating…' : 'Preview Diff',
          }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            disabled: !canApply,
            onClick: () => void onApply(),
            children: applying ? 'Applying…' : 'Apply Backup',
          }),
        ],
      }),
    ],
  })
}

function RouteBackupModal({ ctx, routeId, onApplied, onClose }) {
  const state = useRouteBackupState({ ctx, routeId, onApplied, onClose })

  return jsxs('div', {
    className: 'hw-backup-modal',
    role: 'dialog',
    'aria-label': `Import route configuration backup for ${routeId}`,
    children: [
      jsx(RouteBackupModalHeader, {
        routeId,
        applying: state.applying,
        onClose,
      }),
      jsx(RouteBackupControls, {
        routeId,
        rawJson: state.rawJson,
        previewLoading: state.previewLoading,
        applying: state.applying,
        canApply: state.canApply,
        onFileChange: state.handleFileChange,
        onJsonChange: state.handleJsonChange,
        onPreview: () => state.parseAndPreview(state.rawJson, state.applyWorkspaceDir),
        onApply: state.handleApply,
      }),
      state.activeError
        ? jsx('div', {
            role: 'alert',
            className: 'hw-status-err',
            children: state.activeError,
          })
        : null,
      jsx(BackupPreviewView, {
        preview: state.preview,
        applyWorkspaceDir: state.applyWorkspaceDir,
        onToggleWorkspaceDir: state.handleToggleWorkspaceDir,
        loading: state.previewLoading || state.applying,
      }),
    ],
  })
}

// --- components/route-card/RouteHealthDrawer.mjs ---

function formatHealthCheckDetails(details) {
  if (!details || typeof details !== 'object') {
    return ''
  }
  const parts = []
  if (details.paused === true) {
    parts.push('paused')
  }
  if (typeof details.mode === 'string' && details.mode) {
    parts.push(`mode=${details.mode}`)
  }
  if (typeof details.age_sec === 'number' && typeof details.threshold_sec === 'number') {
    parts.push(`age=${Math.round(details.age_sec)}s / ${details.threshold_sec}s`)
  }
  if (typeof details.pending_count === 'number' && details.pending_count > 0) {
    parts.push(`pending=${details.pending_count}`)
  }
  if (typeof details.consecutive_triage_errors === 'number' && details.consecutive_triage_errors > 0) {
    parts.push(`streak=${details.consecutive_triage_errors}`)
  }
  if (Array.isArray(details.failing_sources) && details.failing_sources.length > 0) {
    parts.push(`failing=${details.failing_sources.join(', ')}`)
  }
  if (typeof details.workspace_dir === 'string' && details.workspace_dir) {
    parts.push(`dir=${details.workspace_dir}`)
  }
  return parts.join(' · ')
}

function RouteHealthPill({ health, open, onToggle }) {
  const info = summarizeRouteHealth(health)
  if (!info) {
    return null
  }
  return jsxs('button', {
    type: 'button',
    className: `hw-health-pill ${info.toneClass}`,
    'aria-expanded': open,
    title: info.summary || 'Toggle deterministic route health diagnostics',
    onClick: onToggle,
    children: [
      jsx('span', { className: 'hw-health-dot', 'aria-hidden': 'true' }),
      jsx('span', { children: info.pillLabel }),
      jsx('span', {
        className: 'hw-health-chevron',
        'aria-hidden': 'true',
        children: open ? '▾' : '▸',
      }),
    ],
  })
}

function RouteHealthDrawer({ health, loading, error, onRefresh }) {
  const info = summarizeRouteHealth(health)
  if (!info) {
    return null
  }
  return jsxs('div', {
    className: 'hw-health-drawer',
    role: 'region',
    'aria-label': 'Route health diagnostics',
    children: [
      jsxs('div', {
        className: 'hw-health-drawer-head',
        children: [
          jsxs('div', {
            className: 'hw-health-drawer-summary',
            children: [
              jsx('strong', { children: 'Health Diagnostics' }),
              info.summary ? jsx('span', { className: 'hw-hint', children: info.summary }) : null,
              info.checkedAt
                ? jsx('span', {
                    className: 'hw-hint',
                    children: `Checked ${formatTimestamp(info.checkedAt)}`,
                  })
                : null,
            ],
          }),
          jsx(Button, {
            type: 'button',
            size: 'sm',
            variant: 'outline',
            disabled: loading,
            onClick: () => void onRefresh(),
            children: loading ? 'Refreshing…' : 'Refresh',
          }),
        ],
      }),
      error
        ? jsx('div', {
            role: 'alert',
            className: 'hw-status-err',
            children: error,
          })
        : null,
      jsx('div', {
        className: 'hw-health-check-list',
        children: info.checks.map((check) => {
          const detailsText = formatHealthCheckDetails(check.details)
          return jsxs(
            'div',
            {
              className: 'hw-health-check-row',
              children: [
                jsxs('div', {
                  className: 'hw-health-check-main',
                  children: [
                    jsx(Badge, {
                      variant: healthCheckVariant(check.status),
                      children: String(check.status || 'ok').toUpperCase(),
                    }),
                    jsx('code', { className: 'hw-mono hw-health-check-code', children: check.code }),
                    jsx('span', { className: 'hw-health-check-msg', children: check.message }),
                  ],
                }),
                detailsText
                  ? jsx('span', { className: 'hw-mono hw-hint', children: detailsText })
                  : null,
              ],
            },
            check.code
          )
        }),
      }),
    ],
  })
}

// --- components/route-card/RouteStatusSection.mjs ---

function RouteHeaderSection({
  ctx,
  route,
  routeId,
  trackedCount,
  activeTimersCount,
  isDirty,
  pendingManualWake,
  routeSourceErrorsCount,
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
  onToggleHealth,
  onRefreshHealth,
  exportingBackup,
  backupOpen,
  onExportBackup,
  onToggleBackup,
  onBackupApplied,
}) {
  return jsxs('header', {
    className: 'hw-card-header',
    children: [
      jsxs('div', {
        className: 'hw-card-header-top',
        children: [
          jsxs('div', {
            className: 'hw-card-title-group',
            children: [
              jsx('h2', { className: 'hw-route-title', children: routeId }),
              jsx(RouteHealthPill, {
                health: healthReport,
                open: healthOpen,
                onToggle: onToggleHealth,
              }),
              jsx(Badge, {
                variant: 'secondary',
                children: `${trackedCount} tracked ${trackedCount === 1 ? 'event' : 'events'}`,
              }),
              activeTimersCount > 0
                ? jsx(Badge, {
                    variant: 'secondary',
                    children: `${activeTimersCount} active ${
                      activeTimersCount === 1 ? 'timer' : 'timers'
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
              routeSourceErrorsCount > 0
                ? jsx(Badge, {
                    variant: 'destructive',
                    children: `${routeSourceErrorsCount} source ${
                      routeSourceErrorsCount === 1 ? 'error' : 'errors'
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
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: 'outline',
                disabled: exportingBackup || deleting,
                onClick: () => void onExportBackup(),
                children: exportingBackup ? 'Exporting…' : 'Export JSON',
              }),
              jsx(Button, {
                type: 'button',
                size: 'sm',
                variant: backupOpen ? 'default' : 'outline',
                disabled: deleting,
                onClick: onToggleBackup,
                children: backupOpen ? 'Close Import' : 'Import JSON',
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
      pendingManualWake || wakeFeedback || saveFeedback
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
      healthOpen
        ? jsx(RouteHealthDrawer, {
            health: healthReport,
            loading: healthLoading,
            error: healthError,
            onRefresh: onRefreshHealth,
          })
        : null,
      backupOpen
        ? jsx(RouteBackupModal, {
            ctx,
            routeId,
            onApplied: onBackupApplied,
            onClose: onToggleBackup,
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
  })
}

function RouteActivitySection({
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
}) {
  return [
    /* 5. Active Follow-Up Timers */
    jsxs(
      CollapsibleSection,
      {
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
                                      : [linkedTitle, linkedSender ? `(${linkedSender})` : '']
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
                  jsx('span', {
                    className: 'hw-label',
                    children: 'Delay (e.g. 1h30m, 45m, 2d)',
                  }),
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
                className: timerFeedback.kind === 'error' ? 'hw-status-err' : 'hw-status-ok',
                children: timerFeedback.text,
              })
            : null,
        ],
      },
      'timers'
    ),

    /* 6. Recent Wake Runs & Source Errors */
    jsxs(
      CollapsibleSection,
      {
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
                                    run.fetched_items != null ? String(run.fetched_items) : '—',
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
                                    onExplainItem:
                                      ctx && routeId
                                        ? (source, itemId) =>
                                            ctx.rest(
                                              '/routes/' +
                                                encodeURIComponent(routeId) +
                                                '/items/explain?source=' +
                                                encodeURIComponent(source) +
                                                '&item_id=' +
                                                encodeURIComponent(itemId)
                                            )
                                        : null,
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
      },
      'runs'
    ),
  ]
}

// --- components/RouteCard.mjs ---

function RouteCard({ ctx, entry, availableSources, modelOptions, onRefresh, refreshNonce }) {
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

// --- components/WaltzPage.mjs ---

function WaltzPage({ ctx }) {
  const [overview, setOverview] = useState(null)
  const [modelOptions, setModelOptions] = useState(EMPTY_MODEL_OPTIONS)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState(null)
  const [showDocs, setShowDocs] = useState(false)
  const [refreshNonce, setRefreshNonce] = useState(0)

  useEffect(() => {
    installStyles()
  }, [])

  const loadModelOptions = useCallback(async () => {
    if (!host || typeof host.request !== 'function') {
      return
    }
    try {
      const res = await host.request('model.options', {})
      setModelOptions(normalizeModelOptions(res))
    } catch {
      // Degrade gracefully on older or offline hosts without breaking the page.
    }
  }, [])

  const loadOverview = useCallback(
    async (isInitial) => {
      if (isInitial) {
        setLoading(true)
      } else {
        setRefreshing(true)
      }
      setError(null)
      void loadModelOptions()
      try {
        const data = await ctx.rest('/overview')
        setOverview(data)
        setRefreshNonce((prev) => prev + 1)
      } catch (err) {
        setError(errorMessage(err, 'Failed to load Hermes Waltz overview.'))
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [ctx, loadModelOptions]
  )

  useEffect(() => {
    void loadOverview(true)
  }, [loadOverview])

  const routes = overview && Array.isArray(overview.routes) ? overview.routes : []
  const availableSources =
    overview && Array.isArray(overview.available_sources) ? overview.available_sources : []
  const dbPath = overview ? overview.db_path : null

  return jsx('div', {
    className: 'hw-page',
    children: jsxs('div', {
      className: 'hw-container',
      children: [
        /* Header Bar */
        jsxs('header', {
          className: 'hw-header',
          children: [
            jsxs('div', {
              className: 'hw-header-left',
              children: [
                jsxs('div', {
                  className: 'hw-title-row',
                  children: [
                    jsx('h1', { className: 'hw-title', children: 'Hermes Waltz' }),
                    !overview
                      ? null
                      : jsx(Badge, {
                          variant: dbPath ? 'secondary' : 'outline',
                          className: 'hw-mono hw-db-badge',
                          title: dbPath || 'Database not initialized yet',
                          children: jsx('span', {
                            className: 'hw-db-badge-text',
                            children: dbPath ? `DB: ${dbPath}` : 'Not initialized yet',
                          }),
                        }),
                  ],
                }),
                jsx('p', {
                  className: 'hw-subtitle',
                  children:
                    'Configure proactive routes, Inbox sources, quiet hours, triage policy, and follow-up timers.',
                }),
              ],
            }),
            jsxs('div', {
              className: 'hw-header-actions',
              children: [
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: showDocs ? 'default' : 'outline',
                  onClick: () => setShowDocs((prev) => !prev),
                  children: showDocs ? 'Hide Operator Skill' : 'Operator Skill (SKILL.md)',
                }),
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: 'outline',
                  disabled: loading || refreshing,
                  onClick: () => void loadOverview(false),
                  children: refreshing ? 'Refreshing…' : 'Refresh',
                }),
              ],
            }),
          ],
        }),

        /* Collapsible Operator Skill (SKILL.md) Panel */
        showDocs
          ? jsx(OperatorDocsPanel, {
              ctx,
              onClose: () => setShowDocs(false),
            })
          : null,

        /* Error Banner */
        error
          ? jsxs('div', {
              className: 'hw-alert-box',
              role: 'alert',
              children: [
                jsx('span', {
                  className: 'hw-status-err',
                  children: `Failed to load Hermes Waltz data: ${error}`,
                }),
                jsx(Button, {
                  type: 'button',
                  size: 'sm',
                  variant: 'outline',
                  onClick: () => void loadOverview(false),
                  children: 'Retry',
                }),
              ],
            })
          : null,

        /* Body: Loading, Empty State, or Route Cards */
        loading && !overview
          ? jsx('p', { className: 'hw-subtitle', children: 'Loading Hermes Waltz routes…' })
          : routes.length === 0
            ? jsxs('section', {
                className: 'hw-empty',
                children: [
                  jsx('h2', { className: 'hw-empty-title', children: 'No bound Waltz routes yet' }),
                  jsxs('p', {
                    className: 'hw-empty-body',
                    children: [
                      'Bind a route inside any active Hermes chat channel (Discord, Telegram, Hermes Web, or CLI) by running ',
                      jsx('code', { className: 'hw-mono hw-code-pill', children: 'waltz_bind' }),
                      ' (for example: ',
                      jsx('code', {
                        className: 'hw-mono hw-code-pill',
                        children: 'waltz_bind(route_id="personal", sources=["googlecalendar", "gmail"])',
                      }),
                      '). Once bound, your routes will appear here for live configuration.',
                    ],
                  }),
                ],
              })
            : routes.map((entry) =>
                jsx(
                  RouteCard,
                  {
                    ctx,
                    entry,
                    availableSources,
                    modelOptions,
                    onRefresh: () => loadOverview(false),
                    refreshNonce,
                  },
                  entry.route && entry.route.route_id ? entry.route.route_id : 'route'
                )
              ),
      ],
    }),
  })
}

// --- index.mjs ---

export default {
  id: 'hermes-waltz',
  name: 'Hermes Waltz',
  register(ctx) {
    if (typeof ctx.onDispose === 'function') {
      ctx.onDispose(installStyles())
    } else {
      installStyles()
    }

    const contributions = [
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: ROUTE, label: 'Waltz', codicon: 'bell' },
      },
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: ROUTE },
        render: () => jsx(WaltzPage, { ctx }),
        title: 'Waltz',
      },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: 'hermes-waltz.open',
          label: 'Open Hermes Waltz',
          keywords: ['waltz', 'hermes-waltz', 'proactive', 'brief', 'followup', 'inbox'],
          run: () => host.navigate(ROUTE),
        },
      },
    ]

    if (typeof ctx.registerMany === 'function') {
      ctx.registerMany(contributions)
    } else if (typeof ctx.register === 'function') {
      for (const item of contributions) {
        ctx.register(item)
      }
    }
  },
}
