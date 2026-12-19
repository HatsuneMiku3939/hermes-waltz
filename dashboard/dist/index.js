/* Hermes Waltz dashboard tab (zero-build vanilla JS using window.__HERMES_PLUGIN_SDK__). */
(() => {
  const SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK || !window.__HERMES_PLUGINS__) {
    return;
  }

  const { React } = SDK;
  const { useState, useEffect, useCallback } = SDK.hooks;
  const { Card, CardHeader, CardTitle, CardContent, Badge, Button, Input } = SDK.components;

  const PLUGIN_NAME = "hermes-waltz";
  const API = "/api/plugins/hermes-waltz";
  const h = React.createElement;

  async function apiRequest(url, options) {
    const opts = Object.assign({ credentials: "same-origin" }, options || {});
    const headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    if (opts.body !== undefined && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    opts.headers = headers;

    const response = await window.fetch(url, opts);
    let data = null;
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_err) {
        data = null;
      }
    }

    if (!response.ok) {
      const detail =
        (data && (data.detail || data.error || data.message)) ||
        text ||
        `HTTP ${response.status}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  function normalizeSourceName(entry) {
    if (typeof entry === "string") {
      return entry.trim().toLowerCase();
    }
    if (entry && typeof entry === "object" && typeof entry.type === "string") {
      return entry.type.trim().toLowerCase();
    }
    return "";
  }

  function normalizeSourceList(entries) {
    const seen = new Set();
    const out = [];
    for (const entry of entries || []) {
      const name = normalizeSourceName(entry);
      if (name && !seen.has(name)) {
        seen.add(name);
        out.push(name);
      }
    }
    return out;
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "—";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return String(isoString);
    }
    return parsed.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function decisionBadgeTone(decision) {
    if (decision === "notified" || decision === "delivered") {
      return "default";
    }
    if (decision === "error" || decision === "failed") {
      return "destructive";
    }
    return "secondary";
  }

  function RouteCard({ entry, availableSources, onRefresh }) {
    const route = entry.route || {};
    const routeId = route.route_id || "";
    const activeTimers = Array.isArray(entry.active_timers) ? entry.active_timers : [];
    const recentRuns = Array.isArray(entry.recent_runs) ? entry.recent_runs : [];
    const routeSourceErrors = Array.isArray(entry.source_errors) ? entry.source_errors : [];
    const trackedCount = Number(entry.tracked_events_count || 0);

    const routeSourcesKey = JSON.stringify(route.sources || []);
    const [selectedSources, setSelectedSources] = useState(() =>
      normalizeSourceList(route.sources)
    );
    const [pollInterval, setPollInterval] = useState(() =>
      route.poll_interval_sec !== undefined && route.poll_interval_sec !== null
        ? String(route.poll_interval_sec)
        : "600"
    );
    const [dailyBriefTime, setDailyBriefTime] = useState(() => route.daily_brief_time || "");
    const [timezone, setTimezone] = useState(() => route.timezone || "UTC");

    const [saving, setSaving] = useState(false);
    const [saveStatus, setSaveStatus] = useState(null);
    const [confirmingDelete, setConfirmingDelete] = useState(false);
    const [deleting, setDeleting] = useState(false);

    const [followupTitle, setFollowupTitle] = useState("");
    const [followupDelay, setFollowupDelay] = useState("30");
    const [addingTimer, setAddingTimer] = useState(false);
    const [cancellingTimerId, setCancellingTimerId] = useState(null);
    const [timerFeedback, setTimerFeedback] = useState(null);

    useEffect(() => {
      setSelectedSources(normalizeSourceList(route.sources));
      setPollInterval(
        route.poll_interval_sec !== undefined && route.poll_interval_sec !== null
          ? String(route.poll_interval_sec)
          : "600"
      );
      setDailyBriefTime(route.daily_brief_time || "");
      setTimezone(route.timezone || "UTC");
    }, [
      routeId,
      routeSourcesKey,
      route.poll_interval_sec,
      route.daily_brief_time,
      route.timezone,
      route.updated_at,
    ]);

    const allSourceOptions = normalizeSourceList([
      ...(availableSources || []),
      ...(route.sources || []),
      ...selectedSources,
    ]);

    const toggleSource = (sourceName) => {
      setSaveStatus(null);
      setSelectedSources((prev) => {
        if (prev.includes(sourceName)) {
          return prev.filter((item) => item !== sourceName);
        }
        return [...prev, sourceName];
      });
    };

    const handleSaveSettings = async (event) => {
      event.preventDefault();
      setSaveStatus(null);

      const parsedPoll = Number(pollInterval);
      if (!Number.isInteger(parsedPoll) || parsedPoll < 0) {
        setSaveStatus({
          kind: "error",
          text: "Poll interval must be a non-negative whole number of seconds.",
        });
        return;
      }

      const trimmedBrief = dailyBriefTime.trim();
      const trimmedTz = timezone.trim();
      if (!trimmedTz) {
        setSaveStatus({
          kind: "error",
          text: "Timezone is required (e.g. Asia/Tokyo or UTC).",
        });
        return;
      }

      setSaving(true);
      try {
        await apiRequest(`${API}/routes/${encodeURIComponent(routeId)}`, {
          method: "PUT",
          body: JSON.stringify({
            sources: selectedSources,
            poll_interval_sec: parsedPoll,
            daily_brief_time: trimmedBrief ? trimmedBrief : null,
            timezone: trimmedTz,
          }),
        });
        setSaveStatus({ kind: "success", text: "Settings saved." });
        await onRefresh();
      } catch (err) {
        setSaveStatus({
          kind: "error",
          text: err && err.message ? err.message : "Failed to save settings.",
        });
      } finally {
        setSaving(false);
      }
    };

    const handleDeleteRoute = async () => {
      setDeleting(true);
      setSaveStatus(null);
      try {
        await apiRequest(`${API}/routes/${encodeURIComponent(routeId)}`, {
          method: "DELETE",
        });
        await onRefresh();
      } catch (err) {
        setSaveStatus({
          kind: "error",
          text: err && err.message ? err.message : "Failed to delete route.",
        });
        setDeleting(false);
        setConfirmingDelete(false);
      }
    };

    const handleAddTimer = async (event) => {
      event.preventDefault();
      setTimerFeedback(null);

      const title = followupTitle.trim();
      if (!title) {
        setTimerFeedback({ kind: "error", text: "Enter a follow-up title." });
        return;
      }
      const delay = Number(followupDelay);
      if (Number.isNaN(delay) || delay < 0) {
        setTimerFeedback({
          kind: "error",
          text: "Delay minutes must be a non-negative number.",
        });
        return;
      }

      setAddingTimer(true);
      try {
        await apiRequest(`${API}/routes/${encodeURIComponent(routeId)}/timers`, {
          method: "POST",
          body: JSON.stringify({
            title,
            delay_minutes: delay,
          }),
        });
        setFollowupTitle("");
        setTimerFeedback({ kind: "success", text: "Follow-up scheduled." });
        await onRefresh();
      } catch (err) {
        setTimerFeedback({
          kind: "error",
          text: err && err.message ? err.message : "Failed to add follow-up timer.",
        });
      } finally {
        setAddingTimer(false);
      }
    };

    const handleCancelTimer = async (timerId) => {
      setTimerFeedback(null);
      setCancellingTimerId(timerId);
      try {
        await apiRequest(
          `${API}/routes/${encodeURIComponent(routeId)}/timers/${encodeURIComponent(timerId)}`,
          { method: "DELETE" }
        );
        await onRefresh();
      } catch (err) {
        setTimerFeedback({
          kind: "error",
          text: err && err.message ? err.message : "Failed to cancel timer.",
        });
      } finally {
        setCancellingTimerId(null);
      }
    };

    return h(
      Card,
      { className: "overflow-hidden" },
      h(
        CardHeader,
        { className: "space-y-2 border-b border-border/60 pb-4" },
        h(
          "div",
          { className: "flex flex-wrap items-center justify-between gap-2" },
          h(
            "div",
            { className: "flex flex-wrap items-center gap-2" },
            h(CardTitle, { className: "text-lg" }, routeId),
            h(
              Badge,
              { tone: "secondary" },
              `${trackedCount} tracked ${trackedCount === 1 ? "event" : "events"}`
            ),
            routeSourceErrors.length > 0 &&
              h(
                Badge,
                { tone: "destructive" },
                `${routeSourceErrors.length} source ${
                  routeSourceErrors.length === 1 ? "error" : "errors"
                }`
              )
          )
        ),
        h(
          "div",
          {
            className:
              "grid gap-1 text-xs text-muted-foreground sm:grid-cols-3",
          },
          h(
            "div",
            { className: "truncate", title: route.session_key || "" },
            h("span", { className: "font-medium text-foreground/80" }, "Session: "),
            h(
              "code",
              { className: "rounded bg-muted px-1 py-0.5 font-mono text-[11px]" },
              route.session_key || "—"
            )
          ),
          h(
            "div",
            null,
            h("span", { className: "font-medium text-foreground/80" }, "Seeded: "),
            formatTimestamp(route.seeded_at)
          ),
          h(
            "div",
            null,
            h("span", { className: "font-medium text-foreground/80" }, "Last daily brief: "),
            route.last_daily_brief_date || "—"
          )
        )
      ),
      h(
        CardContent,
        { className: "space-y-6 pt-5" },

        /* Settings Editor Form */
        h(
          "form",
          { onSubmit: handleSaveSettings, className: "space-y-4" },
          h("h3", { className: "text-sm font-semibold" }, "Route Settings"),
          h(
            "div",
            { className: "space-y-2" },
            h(
              "div",
              { className: "text-xs font-medium text-muted-foreground" },
              "Inbox Sources"
            ),
            allSourceOptions.length === 0
              ? h(
                  "p",
                  { className: "text-xs text-muted-foreground" },
                  "No Inbox sources registered."
                )
              : h(
                  "div",
                  { className: "flex flex-wrap gap-3" },
                  allSourceOptions.map((sourceName) => {
                    const checked = selectedSources.includes(sourceName);
                    return h(
                      "label",
                      {
                        key: sourceName,
                        className:
                          "flex cursor-pointer items-center gap-2 rounded-md border border-border/70 px-2.5 py-1.5 text-sm hover:bg-muted/40",
                      },
                      h("input", {
                        type: "checkbox",
                        checked,
                        onChange: () => toggleSource(sourceName),
                        className: "h-4 w-4 accent-primary",
                      }),
                      h("span", null, sourceName)
                    );
                  })
                )
          ),
          h(
            "div",
            { className: "grid gap-3 sm:grid-cols-3" },
            h(
              "label",
              { className: "space-y-1 text-xs" },
              h(
                "span",
                { className: "block font-medium text-muted-foreground" },
                "Poll Interval (seconds)"
              ),
              h(Input, {
                type: "number",
                min: 0,
                step: 1,
                value: pollInterval,
                onChange: (e) => {
                  setSaveStatus(null);
                  setPollInterval(e.target.value);
                },
                "aria-label": `Poll interval for ${routeId}`,
              })
            ),
            h(
              "label",
              { className: "space-y-1 text-xs" },
              h(
                "span",
                { className: "block font-medium text-muted-foreground" },
                "Daily Brief Time (HH:MM, optional)"
              ),
              h(Input, {
                type: "text",
                placeholder: "08:00",
                value: dailyBriefTime,
                onChange: (e) => {
                  setSaveStatus(null);
                  setDailyBriefTime(e.target.value);
                },
                "aria-label": `Daily brief time for ${routeId}`,
              })
            ),
            h(
              "label",
              { className: "space-y-1 text-xs" },
              h(
                "span",
                { className: "block font-medium text-muted-foreground" },
                "Timezone (IANA)"
              ),
              h(Input, {
                type: "text",
                placeholder: "Asia/Tokyo",
                value: timezone,
                onChange: (e) => {
                  setSaveStatus(null);
                  setTimezone(e.target.value);
                },
                "aria-label": `Timezone for ${routeId}`,
              })
            )
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center justify-between gap-2 pt-1" },
            h(
              "div",
              { className: "flex flex-wrap items-center gap-2" },
              h(
                Button,
                { type: "submit", disabled: saving || deleting },
                saving ? "Saving…" : "Save Settings"
              ),
              saveStatus &&
                h(
                  "span",
                  {
                    role: saveStatus.kind === "error" ? "alert" : "status",
                    className:
                      saveStatus.kind === "error"
                        ? "text-xs text-destructive"
                        : "text-xs text-emerald-600 dark:text-emerald-400",
                  },
                  saveStatus.text
                )
            ),
            h(
              "div",
              { className: "flex items-center gap-2" },
              confirmingDelete
                ? h(
                    React.Fragment,
                    null,
                    h(
                      Button,
                      {
                        type: "button",
                        variant: "destructive",
                        size: "sm",
                        disabled: deleting,
                        onClick: handleDeleteRoute,
                      },
                      deleting ? "Deleting…" : "Confirm Delete"
                    ),
                    h(
                      Button,
                      {
                        type: "button",
                        variant: "outline",
                        size: "sm",
                        disabled: deleting,
                        onClick: () => setConfirmingDelete(false),
                      },
                      "Cancel"
                    )
                  )
                : h(
                    Button,
                    {
                      type: "button",
                      variant: "outline",
                      size: "sm",
                      disabled: saving || deleting,
                      onClick: () => setConfirmingDelete(true),
                    },
                    "Delete Route"
                  )
            )
          )
        ),

        /* Active Follow-up Timers Section */
        h(
          "section",
          { className: "space-y-3 border-t border-border/60 pt-4" },
          h(
            "div",
            { className: "flex items-center justify-between gap-2" },
            h("h3", { className: "text-sm font-semibold" }, "Active Follow-up Timers"),
            h(Badge, { tone: "secondary" }, String(activeTimers.length))
          ),
          activeTimers.length === 0
            ? h(
                "p",
                { className: "text-xs text-muted-foreground" },
                "No pending follow-up timers."
              )
            : h(
                "div",
                { className: "space-y-2" },
                activeTimers.map((timer) => {
                  const itemSource =
                    typeof timer.item_source === "string" && timer.item_source.trim()
                      ? timer.item_source.trim()
                      : "";
                  const itemId =
                    typeof timer.item_id === "string" && timer.item_id.trim()
                      ? timer.item_id.trim()
                      : "";
                  const snapshot =
                    timer && timer.item_snapshot && typeof timer.item_snapshot === "object"
                      ? timer.item_snapshot
                      : null;
                  const inboxMeta =
                    snapshot && snapshot.metadata && typeof snapshot.metadata === "object"
                      ? snapshot.metadata
                      : null;
                  const linkedTitle = inboxMeta
                    ? [inboxMeta.title, inboxMeta.subject, inboxMeta.summary, inboxMeta.label].find(
                        (v) => typeof v === "string" && v.trim()
                      ) || ""
                    : "";
                  const linkedSender = inboxMeta
                    ? [inboxMeta.sender, inboxMeta.organizer].find(
                        (v) => typeof v === "string" && v.trim()
                      ) || ""
                    : "";
                  const linkedSnippet =
                    inboxMeta && typeof inboxMeta.snippet === "string"
                      ? inboxMeta.snippet.trim()
                      : "";
                  return h(
                    "div",
                    {
                      key: timer.id,
                      className:
                        "flex flex-wrap items-center justify-between gap-2 rounded-md border border-border/60 p-2.5 text-sm",
                    },
                    h(
                      "div",
                      { className: "min-w-0 space-y-1" },
                      h("div", { className: "font-medium" }, timer.title),
                      h(
                        "div",
                        { className: "text-xs text-muted-foreground" },
                        `Due: ${formatTimestamp(timer.due_at)} · ID: `,
                        h("code", { className: "font-mono text-[11px]" }, timer.id)
                      ),
                      itemSource &&
                        itemId &&
                        h(
                          "div",
                          {
                            className:
                              "flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground",
                          },
                          h(Badge, { tone: "secondary" }, itemSource),
                          h("code", { className: "font-mono text-[11px]" }, itemId),
                          snapshot &&
                            snapshot.found === false &&
                            h(
                              "span",
                              { className: "italic" },
                              "· Reference only (not in inbox when scheduled)"
                            ),
                          linkedTitle && h("span", { className: "truncate" }, `· ${linkedTitle}`),
                          linkedSender &&
                            h("span", { className: "truncate" }, `(${linkedSender})`)
                        ),
                      linkedSnippet &&
                        h(
                          "div",
                          { className: "truncate text-xs text-muted-foreground/80" },
                          linkedSnippet
                        )
                    ),
                    h(
                      Button,
                      {
                        type: "button",
                        variant: "outline",
                        size: "sm",
                        disabled: cancellingTimerId === timer.id,
                        onClick: () => handleCancelTimer(timer.id),
                      },
                      cancellingTimerId === timer.id ? "Cancelling…" : "Cancel"
                    )
                  );
                })
              ),
          h(
            "form",
            {
              onSubmit: handleAddTimer,
              className: "flex flex-wrap items-end gap-2 pt-1",
            },
            h(
              "label",
              { className: "min-w-[180px] flex-1 space-y-1 text-xs" },
              h(
                "span",
                { className: "block font-medium text-muted-foreground" },
                "Add Follow-up"
              ),
              h(Input, {
                type: "text",
                placeholder: "Remind me to check flight status",
                value: followupTitle,
                onChange: (e) => {
                  setTimerFeedback(null);
                  setFollowupTitle(e.target.value);
                },
                "aria-label": `Follow-up title for ${routeId}`,
              })
            ),
            h(
              "label",
              { className: "w-32 space-y-1 text-xs" },
              h(
                "span",
                { className: "block font-medium text-muted-foreground" },
                "Delay (min)"
              ),
              h(Input, {
                type: "number",
                min: 0,
                step: 1,
                value: followupDelay,
                onChange: (e) => {
                  setTimerFeedback(null);
                  setFollowupDelay(e.target.value);
                },
                "aria-label": `Follow-up delay minutes for ${routeId}`,
              })
            ),
            h(
              Button,
              { type: "submit", size: "sm", disabled: addingTimer },
              addingTimer ? "Adding…" : "Add"
            )
          ),
          timerFeedback &&
            h(
              "p",
              {
                role: timerFeedback.kind === "error" ? "alert" : "status",
                className:
                  timerFeedback.kind === "error"
                    ? "text-xs text-destructive"
                    : "text-xs text-emerald-600 dark:text-emerald-400",
              },
              timerFeedback.text
            )
        ),

        /* Recent Wake Runs Section */
        h(
          "section",
          { className: "space-y-2 border-t border-border/60 pt-4" },
          h(
            "div",
            { className: "flex items-center justify-between gap-2" },
            h("h3", { className: "text-sm font-semibold" }, "Recent Wake Runs"),
            h(Badge, { tone: "secondary" }, String(recentRuns.length))
          ),
          recentRuns.length === 0
            ? h(
                "p",
                { className: "text-xs text-muted-foreground" },
                "No wake runs recorded yet."
              )
            : h(
                "div",
                { className: "space-y-1.5" },
                recentRuns.map((run) => {
                  const errors = Array.isArray(run.source_errors) ? run.source_errors : [];
                  return h(
                    "div",
                    {
                      key: run.id,
                      className:
                        "space-y-1 rounded-md border border-border/50 bg-muted/20 px-3 py-2 text-xs",
                    },
                    h(
                      "div",
                      { className: "flex flex-wrap items-center justify-between gap-2" },
                      h(
                        "div",
                        { className: "flex flex-wrap items-center gap-2" },
                        h("span", { className: "font-medium" }, run.trigger || "poll"),
                        h(
                          Badge,
                          { tone: decisionBadgeTone(run.decision) },
                          run.decision || "unknown"
                        ),
                        h(
                          "span",
                          { className: "text-muted-foreground" },
                          `changed: ${run.changed_events ?? 0} · due timers: ${
                            run.due_timers ?? 0
                          }`
                        )
                      ),
                      h(
                        "span",
                        { className: "text-muted-foreground" },
                        formatTimestamp(run.finished_at)
                      )
                    ),
                    errors.length > 0 &&
                      h(
                        "ul",
                        { className: "list-disc pl-4 text-destructive" },
                        errors.map((errText, idx) =>
                          h("li", { key: `${run.id}-err-${idx}` }, String(errText))
                        )
                      )
                  );
                })
              )
        )
      )
    );
  }

  function WaltzDashboardPage() {
    const [overview, setOverview] = useState(null);
    const [loading, setLoading] = useState(true);
    const [refreshing, setRefreshing] = useState(false);
    const [error, setError] = useState(null);

    const loadOverview = useCallback(async (isInitial) => {
      if (isInitial) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      setError(null);
      try {
        const data = await apiRequest(`${API}/overview`, { method: "GET" });
        setOverview(data);
      } catch (err) {
        setError(err && err.message ? err.message : "Failed to load Hermes Waltz overview.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    }, []);

    useEffect(() => {
      loadOverview(true);
    }, [loadOverview]);

    const routes = overview && Array.isArray(overview.routes) ? overview.routes : [];
    const availableSources =
      overview && Array.isArray(overview.available_sources)
        ? overview.available_sources
        : [];
    const dbPath = overview ? overview.db_path : null;

    return h(
      "div",
      { className: "space-y-6" },

      /* Header */
      h(
        "div",
        { className: "flex flex-wrap items-start justify-between gap-4" },
        h(
          "div",
          { className: "space-y-1.5" },
          h("h1", { className: "text-3xl font-semibold tracking-tight" }, "Hermes Waltz"),
          h(
            "p",
            { className: "text-sm text-muted-foreground" },
            "Manage proactive assistant routes, Inbox sources, follow-up timers, and recent wake runs."
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center gap-2 pt-1" },
            h(
              Badge,
              {
                tone: dbPath ? "secondary" : "outline",
                className: "max-w-full truncate font-mono text-xs",
                title: dbPath || "Not initialized yet",
              },
              dbPath ? `DB: ${dbPath}` : "Not initialized yet"
            )
          )
        ),
        h(
          Button,
          {
            type: "button",
            variant: "outline",
            disabled: loading || refreshing,
            onClick: () => loadOverview(false),
          },
          refreshing ? "Refreshing…" : "Refresh"
        )
      ),

      /* Error Banner */
      error &&
        h(
          Card,
          null,
          h(
            CardContent,
            { className: "flex flex-wrap items-center justify-between gap-3 py-5 text-sm" },
            h(
              "p",
              { role: "alert", className: "text-destructive" },
              `Failed to load Hermes Waltz data: ${error}`
            ),
            h(
              Button,
              { type: "button", size: "sm", onClick: () => loadOverview(false) },
              "Retry"
            )
          )
        ),

      /* Loading State */
      loading
        ? h(
            "div",
            {
              role: "status",
              className:
                "flex min-h-[200px] items-center justify-center text-sm text-muted-foreground",
            },
            "Loading Hermes Waltz…"
          )
        : !error && routes.length === 0
        ? /* Empty State */
          h(
            Card,
            null,
            h(
              CardHeader,
              null,
              h(CardTitle, { className: "text-base" }, "No Waltz routes bound yet")
            ),
            h(
              CardContent,
              { className: "space-y-2 text-sm text-muted-foreground" },
              h(
                "p",
                null,
                "Bind a route from any active Hermes chat channel (Discord, Telegram, Web, or CLI) to start receiving scheduled daily briefs, context-switch alerts, and follow-up reminders."
              ),
              h(
                "p",
                null,
                "Send at least one message in your target channel, then invoke ",
                h(
                  "code",
                  { className: "rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-foreground" },
                  "waltz_bind"
                ),
                " (for example, ask Hermes to bind your ",
                h(
                  "code",
                  { className: "rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-foreground" },
                  "personal"
                ),
                " Waltz route to that channel). Once bound, click Refresh to configure it here."
              )
            )
          )
        : /* Route Cards */
          h(
            "div",
            { className: "space-y-5" },
            routes.map((entry) =>
              h(RouteCard, {
                key: (entry.route && entry.route.route_id) || Math.random(),
                entry,
                availableSources,
                onRefresh: () => loadOverview(false),
              })
            )
          )
    );
  }

  window.__HERMES_PLUGINS__.register(PLUGIN_NAME, WaltzDashboardPage);
})();
