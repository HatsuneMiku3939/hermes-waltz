---
slug: dry-run-triage-rule
category: live
badge: Verified in daily use
title: Simulate a new inbox rule on past mail before turning it on
input_summary: Past inbox items, a past run, or a sample message you type in chat
result_summary: Previews what would stay silent and what would alert you in chat, with nothing saved and no external actions run
inbox_source: Any bound source
action_tools: None (read-only preview)
triage_mode: light or full
read_permissions: Past inbox events and recent runs for your bound route (read-only)
write_permissions: None (preview only; rules save only when you confirm)
stop_condition: Draft rules never save on their own; Hermes waits for your confirmation
---

## Configure by telling Hermes

Ask Hermes in your bound channel to search past emails and preview a draft rule before saving it.

```prompt
ack: Checked recent newsletter and receipt emails from your "personal" route and ran a read-only preview with your draft rule. Nothing was saved.
Search my personal Waltz route for recent newsletter or receipt emails, and preview this draft Gmail rule without saving it:
archive weekly product newsletters without notifying me, but alert me in chat if an email mentions billing, security, or account changes.
Show me how the draft rule compares against my current rules.
```

## What it looks like

Hermes pulls matching past emails from your route (or uses a sample message you type in chat) and shows the simulated outcome before any live poll uses the rule.

```chat-result
channel: #personal, Triage Sandbox preview
badge: DRY RUN, 0 writes
tone: live
time: 9:10 AM
message: **Preview diff:** 1 new Gmail rule (weekly newsletters), 0 conflicts with existing rules.
• Weekly changelog: matches the draft rule -> would archive silently.
• Billing address updated: hits the billing stop condition -> would alert `#personal`.
Reply "save it" if you want me to turn this rule on.
```

## How to verify

1. Check the Webapp sidebar to confirm your saved rules did not change during the preview.
2. Confirm no emails moved or changed state in Gmail.
3. Reply to save only after the preview matches what you want.
