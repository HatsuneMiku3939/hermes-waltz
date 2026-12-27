---
slug: github-issue-kanban-triage
category: recipe
badge: Example recipe
title: Investigate new GitHub issues and create a Linear ticket
input_summary: New bug or feature issue notifications polled via GitHub MCP
result_summary: Summarizes relevant workspace context and creates a Linear Backlog issue (or asks for approval) without duplicates
inbox_source: GitHub MCP (list_notifications)
action_tools: Workspace read + Linear (search, create issue)
triage_mode: full
read_permissions: GitHub MCP read (mcp_allowlist: ["github"]), local workspace read, Linear read
write_permissions: Linear issue creation (governed by your Hermes session approval policy)
stop_condition: Existing Linear issue with the same GitHub URL, security vulnerability, or production outage stops creation and escalates in chat
---

## Before you start

1. Connect the [official GitHub MCP server (`github/github-mcp-server`)](https://github.com/github/github-mcp-server) in Hermes following the [Hermes MCP guide](https://hermesagent.com/docs/user-guide/features/mcp), and connect Linear via `manage_connections` (or Linear MCP).
2. Ask Hermes in chat to add `github` to `plugins.entries.hermes-waltz.mcp_allowlist` (or add it directly to `~/.hermes/config.yaml`):

```yaml
plugins:
  entries:
    hermes-waltz:
      mcp_allowlist:
        - github
```

## Configure by telling Hermes

This recipe uses Linear as the target tracker. If you use Notion, Jira, or Trello instead, replace Linear in the prompt with the board tool connected in your Hermes session.

```prompt
ack: Attached GitHub notifications as a custom MCP source and added the GitHub-to-Linear triage rule on route "work".
Attach GitHub MCP list_notifications as a custom source on my work Waltz route.
When a new issue notification arrives, inspect the relevant files in my workspace for a 3-line summary, check whether Linear already has an issue linking to the same GitHub URL, and create a Backlog issue in Linear if not. Then drop the Linear link in chat.
If the issue involves a security vulnerability, production outage, or duplicate ticket, skip creation and notify me in chat immediately.
```

## What it looks like

```chat-result
channel: #work, standard bug issue
badge: DELIVERED, Linear issue created
tone: recipe
time: 4:22 PM
message: **Investigated new GitHub issue and created a Linear Backlog ticket.**
• GitHub: `#214 Timeout when polling large Notion DB`
• Summary: Retry logs duplicate when pagination hits max_results (`waltz/sources/notion.py`)
• Linear: `ENG-142` (no duplicate found)
```

## How to verify

1. Open a test issue or mention yourself, then click **Wake Now** in the Webapp sidebar.
2. Confirm one Linear issue is created (or prompted for approval under your session policy) with no duplicates.
