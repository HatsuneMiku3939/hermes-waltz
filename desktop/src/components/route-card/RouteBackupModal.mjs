import { Badge, Button, Checkbox, Textarea } from '@hermes/plugin-sdk'
import { useCallback, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'
import { errorMessage } from '../../formatters.mjs'

export function buildBackupFilename(routeId, now = new Date()) {
  const safeId =
    String(routeId || 'route')
      .trim()
      .replace(/[^a-zA-Z0-9._-]+/g, '-') || 'route'
  const dateObj = now instanceof Date && !Number.isNaN(now.getTime()) ? now : new Date()
  const ymd = dateObj.toISOString().slice(0, 10).replace(/-/g, '')
  return `waltz-${safeId}-config-${ymd}.json`
}

export function formatBackupPayload(bundle) {
  return `${JSON.stringify(bundle, null, 2)}\n`
}

export function triggerJsonDownload(filename, content) {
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

export async function exportRouteBackupJson(ctx, routeId) {
  const bundle = await ctx.rest('/routes/' + encodeURIComponent(routeId) + '/export')
  const filename = buildBackupFilename(routeId)
  triggerJsonDownload(filename, formatBackupPayload(bundle))
  return { filename, bundle }
}

export function hasWorkspaceDirMismatch(warnings) {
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

export function summarizeDiffLines(diff) {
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

export function BackupPreviewView({ preview, applyWorkspaceDir, onToggleWorkspaceDir, loading }) {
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

export function RouteBackupModal({ ctx, routeId, onApplied, onClose }) {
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
