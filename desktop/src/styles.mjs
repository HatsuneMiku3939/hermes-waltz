import { STYLE_ID } from './constants.mjs'

export const CSS = `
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

export function installStyles() {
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
