---
slug: workout-prep-reminder
category: live
badge: Verified in daily use
title: Trigger a workout prep reminder 3 hours before start
input_summary: Timed workout, bouldering, or training events on Google Calendar
result_summary: Stays silent at first detection, then wakes chat 3 hours before start with gear prep and a suggested session plan from your Notion training log
inbox_source: Google Calendar
action_tools: Notion (read training log)
triage_mode: light
read_permissions: Google Calendar read (within lookahead_hours), Notion read (training log)
write_permissions: None (read-only)
stop_condition: All-day events, cancelled or deleted events, and events already past the lead window are skipped automatically
---

## Configure by telling Hermes

Waltz runs in `light` triage mode with zero write permissions. When the 3-hour reminder wakes your bound channel, Hermes reads your Notion training log and drafts today's session plan.

```prompt
ack: Added the 3-hour workout reminder and Notion training-plan rule to route "personal".
Add a Google Calendar rule to my personal Waltz route.
When you see a timed workout, gym, bouldering, or training event, stay silent at first detection and set a 3-hour lead reminder.
When the 3-hour lead time fires, send a short reminder in chat to pack gear and suggest today's training program based on my training log in Notion.
```

## What it looks like

Waltz saves a 3-hour reminder at first detection without interrupting you, then wakes your channel once 3 hours before the session.

```chat-result
channel: #personal, first detection
badge: TRIAGED_SILENT, remind_before 3h saved
tone: live
mode: silent
trace: TRIAGED_SILENT
message: Saved a 3-hour lead reminder for "Indoor Bouldering Session (18:00)" and kept chat quiet.
---
channel: #personal, 3 hours before start (3:00 PM)
badge: DELIVERED, 3h reminder
tone: live
time: 3:00 PM
message: **Indoor Bouldering Session starts in 3 hours (6:00 PM).**
Pack climbing shoes, chalk bag, and tape. Based on your Notion training log (heavy overhang session 2 days ago, finger fatigue noted), here is a suggested plan for today:
• Warm-up: 15 min traverse and slab problems (V1-V2)
• Main set: 45 min technical balance and footwork drills (V3-V4, avoid crimpy roofs)
• Cool-down: 10 min shoulder and forearm mobility
```

## How to verify

1. Add a test workout event to Google Calendar 4 hours from now.
2. Confirm the first poll logs `TRIAGED_SILENT` with `remind_before: ["3h"]` in Run Trace Inspector.
3. Confirm a single reminder arrives in your bound chat at the 3-hour mark with a session suggestion grounded in your Notion training log.
