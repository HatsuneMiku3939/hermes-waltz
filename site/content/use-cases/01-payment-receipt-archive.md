---
slug: payment-receipt-archive
category: live
badge: Verified in daily use
title: Archive routine payment receipts quietly, escalate anomalies immediately
input_summary: Card approval alerts, subscription receipts, or failed charge emails in Gmail
result_summary: Routine receipts archive silently with zero notifications; failed, unrecognized, or unusual charges alert you in chat
inbox_source: Gmail
action_tools: Gmail (archive, mark read)
triage_mode: full
read_permissions: Gmail read (in:inbox is:unread)
write_permissions: Gmail archive and mark-read (within your Hermes approval policy)
stop_condition: Failed payment, card expiry, refund denial, unfamiliar merchant, unusually high amount, or unclear sender stops archiving and alerts chat
---

## Configure by telling Hermes

Copy this prompt, adjust it for your own subscriptions, and send it in your chat.

```prompt
ack: Added the payment receipt archive and anomaly alert rule to your "personal" route.
Add a Gmail rule to my personal Waltz route.
When a routine card charge or subscription receipt arrives and needs no action, mark it read and archive it without notifying me in chat.
If the email reports a failed payment, card expiry, unusually high amount, unfamiliar merchant, or anything unclear, leave the email untouched in my inbox and alert me in chat right away.
```

## What it looks like

Routine receipts keep your chat stream quiet. Anomalies wake your bound channel without modifying the email.

```chat-result
channel: #personal · Routine receipt
badge: TRIAGED_SILENT · 0 notifications
tone: live
mode: silent
trace: TRIAGED_SILENT
message: Archived your routine subscription receipt and kept chat silent.
---
channel: #personal · Unusual charge
badge: DELIVERED · Automation stopped
tone: danger
time: 2:14 PM
message: **Unusual charge detected.**
An approval email arrived for USD 420.00 at `UNKNOWN-MCHNT`. I skipped archiving and left the email in your inbox.
Do you recognize this charge, or should I look up your bank's dispute contact?
```

## How to verify

1. Check that a routine receipt moved to Gmail **All Mail** with zero chat notifications.
2. Check that a simulated anomaly email stayed in your inbox and triggered a chat alert.
