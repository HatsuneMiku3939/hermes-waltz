---
slug: consolidate-inbox-rules
category: live
badge: Verified in daily use
title: Consolidate scattered inbox rules and verify the diff first
input_summary: Your current inbox rules, auto-actions, and recent mail history
result_summary: Merges overlapping or scattered rules into a cleaner draft, previews how past emails behave, and saves only after approval
inbox_source: Any bound source
action_tools: Route config update (on approval)
triage_mode: light or full
read_permissions: Current route rules and recent inbox history (read-only)
write_permissions: Updates your route rules only after explicit confirmation
stop_condition: Draft consolidations never save on their own; Hermes waits for your approval after showing the preview
---

## Configure by telling Hermes

Ask Hermes in your bound channel to audit your current rules and test a cleaner draft against past emails before saving.

```prompt
ack: Audited your "personal" route rules and previewed a consolidated draft against recent Gmail items. Nothing was saved yet.
Review the inbox rules and auto-actions on my personal Waltz route.
Find overlapping or scattered rules (especially across Gmail classification and cleanup actions), propose a cleaner consolidated draft, and preview it against recent emails so we can check nothing breaks before saving.
```

## What it looks like

Hermes checks your current rules against recent emails and shows what changed before touching your live setup.

```chat-result
channel: #personal, Rule consolidation preview
badge: DRY RUN, 0 writes
tone: live
time: 10:05 AM
message: **Preview diff:** merged 4 overlapping Gmail promo and receipt rules into 2.
• Monthly cloud invoice: still archives silently.
• Newsletter digest: still moves to Trash silently.
• Billing address updated: still hits the anomaly stop condition and alerts `#personal`.
Reply "apply it" to save the cleaned-up rules.
```

## How to verify

1. Check the preview to confirm every kept stop condition still alerts on past anomaly emails.
2. Reply to save only when the preview looks right, then check the updated rules in the Webapp sidebar.
