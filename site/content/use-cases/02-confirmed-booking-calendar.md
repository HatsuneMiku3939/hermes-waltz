---
slug: confirmed-booking-calendar
category: live
badge: Verified in daily use
title: Add confirmed booking emails to a private calendar event
input_summary: Confirmed reservation emails for clinics, restaurants, salons, or hotels
result_summary: Checks for duplicates, creates a private Google Calendar event (inferring an end time if omitted), and posts a one-line summary
inbox_source: Gmail
action_tools: Google Calendar (list, create private event)
triage_mode: full
read_permissions: Gmail read, Google Calendar read (duplicate check)
write_permissions: Google Calendar create private event (visibility=private)
stop_condition: Pending or waitlist status, missing date/start time/timezone, overlapping duplicate event, or a change to an existing booking stops creation and asks in chat
---

## Configure by telling Hermes

Here, **Gmail** is the Inbox source and **Google Calendar** is the action tool.

```prompt
ack: Added the confirmed booking auto_action to route "personal".
Add an auto-action to my personal Waltz route for Gmail.
When a confirmed reservation email arrives with a clear date, start time, and location, check Google Calendar first to make sure no duplicate event exists in that slot.
If the email omits an end time, pick a sensible duration for the booking type (for example, 1 hour).
Create the event with visibility set to private and send me a one-line summary in chat. If the booking is pending, the start time is unclear, or a similar event already exists, skip creation and ask me in chat.
```

## What it looks like

```chat-result
channel: #personal · Confirmed booking
badge: DELIVERED · Auto-Action completed
tone: recipe
time: 11:05 AM
message: **Added your confirmed booking to your private calendar.**
• Event: Smile Dental Checkup (Private)
• Time: Mon, Dec 28, 14:00-15:00 (end time inferred as 1h)
• Duplicate check: No overlapping event found
```

## How to verify

1. Open Google Calendar and confirm the event is marked **Private** with the right date, time, and location.
2. Confirm that subsequent polls do not create duplicate events.
