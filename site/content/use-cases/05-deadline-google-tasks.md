---
slug: deadline-google-tasks
category: live
badge: Verified in daily use
title: Turn emails with clear deadlines into Google Tasks
input_summary: Action emails with an explicit due date or reply cutoff
result_summary: Checks existing open tasks for duplicates, creates a Google Task with the due date, and posts a one-line summary
inbox_source: Gmail
action_tools: Google Tasks (list, create task)
triage_mode: full
read_permissions: Gmail read, Google Tasks list open tasks
write_permissions: Google Tasks create task (within your Hermes approval policy)
stop_condition: Vague timing ("when you have time"), CC-only FYI threads, or an existing open task with the same request skips creation
---

## Configure by telling Hermes

Here, **Gmail** is the Inbox source and **Google Tasks** is the action tool.

```prompt
ack: Added the deadline-to-Google-Tasks auto_action on route "personal".
Add an auto-action to my personal Waltz route for Gmail.
When an email asks me directly to complete something by a specific date, check my open Google Tasks first for duplicates.
If none exists, create a task with the title, due date, and sender summary, then send a one-line confirmation in chat.
Skip vague requests with no concrete date and skip threads where I am only CC'd.
```

## What it looks like

```chat-result
channel: #personal · Deadline email
badge: DELIVERED · Google Task created
tone: recipe
time: 10:18 AM
message: **Created a Google Task from your deadline email.**
• Task: Submit Q4 expense receipts (Finance team)
• Due: Fri, Dec 27
• Duplicate check: No matching open task
```

## How to verify

1. Email yourself a test request such as `"Please submit Q4 receipts by Friday"`.
2. Confirm one task appears in Google Tasks with the due date set and a one-line report arrives in chat.
