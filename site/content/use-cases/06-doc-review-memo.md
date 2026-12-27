---
slug: doc-review-memo
category: recipe
badge: Example recipe
title: Draft a short review memo for document review requests
input_summary: Notion page updates or emails asking you to review a spec or doc
result_summary: Delivers a 3-line summary and 2-3 review questions in chat without posting external comments or approvals
inbox_source: Notion or Gmail
action_tools: None (read-only)
triage_mode: full
read_permissions: Notion database read or Gmail read, local workspace reference read
write_permissions: None (never posts external comments or approves documents)
stop_condition: Minor typo edits or updates where you are not a reviewer stay SILENT
---

## Configure by telling Hermes

Hermes prepares your review notes in chat and stops there. You decide what to post externally.

```prompt
ack: Added the document review memo rule for notion and gmail on route "work".
Add a rule to my work Waltz route for Notion and Gmail.
When a spec or design doc requests my review, wake my chat with a 3-line summary of the main changes and 2-3 specific questions I should check.
Skip typo fixes and general updates where I am not a reviewer, and never post comments or approve external documents directly.
```

## What it looks like

```chat-result
channel: #work · Review request
badge: DELIVERED · Review memo draft
tone: live
time: 3:40 PM
message: **Review requested: `API Rate Limit v2 Spec`**
• Key changes: Burst cap raised from 60 to 120 req/min; 429 responses now include `Retry-After`.
• Question 1: Does the mobile client backoff parser handle `Retry-After` in seconds?
• Question 2: Are internal batch workers exempted under a separate key?
*(No external comments posted. Ask if you want a comment draft.)*
```

## How to verify

1. Move a test Notion page to `In Review` or send a test review request email.
2. Confirm no external comment was created and the review memo draft arrived in your bound chat.
