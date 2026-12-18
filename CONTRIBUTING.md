# Contributing to Hermes Waltz

Thanks for helping make Hermes a quieter, more useful proactive companion. Bug fixes, documentation, reproducible automation recipes, and well-scoped features are all welcome.

## Start with the use case

Waltz is an always-on automation runtime for Hermes Agent, not a second agent framework. It owns deterministic polling, change detection, scheduling, durable state, triage orchestration, and wake delivery. Hermes owns reasoning, tools, connectors, skills, memory, channel UX, and execution approvals.

Before proposing a feature:

1. Describe the operator's problem and the outcome they want, rather than starting with a new adapter or setting.
2. Check whether existing Hermes tools, connectors, skills, or Waltz configuration (`brief_instructions`, `triage_instructions`, `triage_rules`, `auto_actions`, or Custom Connectors) can already achieve that outcome.
3. Explain what Waltz must do that Hermes cannot already do at the appropriate time. If the goal requires proactive change detection, explain which change matters, when the user needs to act, and why periodic polling is justified.
4. Prefer reusable, source-agnostic contracts over one-off integrations. A dedicated source may still make sense when it offers meaningful normalization, reliability, or operator usability that a generic mapping cannot provide.

### Where should the idea go?

| Need | Preferred approach |
| --- | --- |
| Fetch context for a scheduled brief | `brief_instructions` or a workspace skill using tools available to the bound Hermes session. |
| Classify or act on existing Inbox items | Route triage rules, Auto-Actions, or Hermes workspace skills; respect Hermes approval policy. |
| Monitor a supported read-only connector for meaningful changes | Configure a Custom Connector first; explain any missing first-class capabilities. |
| Reliable state, change detection, timers, delivery, or a broadly reusable polling capability | Propose a Waltz feature. |
| A missing tool, connector, or public runtime API in Hermes | Consider an upstream Hermes issue or a separate integration. |

For example, adding a health summary to a morning brief is usually a recipe, not a new periodically polled Inbox source, if the bound Hermes session already has the required read-only health tool and the operator has authorized it. A generic way to monitor explicitly approved read-only tools for actionable changes, on the other hand, may justify a runtime feature.

Recipes and setups are valuable contributions even when no runtime code is needed. Share them in [Recipes & Setups](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/recipes-setups) on GitHub Discussions, rather than opening an issue. Describe the input, desired outcome, necessary permissions, rule or skill instructions, conditions that should stop automation, and verification status. Untested recipes are welcome when clearly labeled. Never include personal data or credentials.

Use [Q&A](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/q-a) for setup and usage questions and [Ideas](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/ideas) to discuss potential features or uncertain runtime gaps. Reserve GitHub Issues for reproducible bugs and concrete changes to Waltz, including documentation improvements. If a discussion reveals a runtime gap, link it from a focused feature request.

## Contribution workflow

- Search [existing discussions](https://github.com/HatsuneMiku3939/hermes-waltz/discussions), [existing issues](https://github.com/HatsuneMiku3939/hermes-waltz/issues) and [pull requests](https://github.com/HatsuneMiku3939/hermes-waltz/pulls) before starting.
- Small bug fixes, tests, and documentation improvements can go directly to a focused PR.
- Discuss new sources, new capabilities, changes to approval or trust boundaries, and substantial refactors in an issue before investing in implementation. Agreement on a design does not guarantee merge; implementation and verification still matter.
- Keep each PR focused, explain the trade-offs, and link the relevant issue if one exists. Open a draft PR if early feedback would help.
- Use English for repository documentation, source comments, and commit messages. See [AGENTS.md](AGENTS.md) for repository-specific rules.

## Architecture and safety

Read the [Core Automation Principles](docs/design/000-principles.md), [Kernel & Plugin Architecture](docs/design/001-architecture.md), and [Sources, Triage & Post-Triage Automation](docs/prd/003-sources-triage-automation.md) before changing runtime behavior.

- Keep `waltz/kernel/` pure Python and SQLite. Do not import Hermes runtime modules (`hermes_cli` or `gateway`) in the kernel; isolate runtime coupling in `waltz/hermes_adapter/` and source-specific logic in `waltz/sources/`.
- Keep polling strictly read-only, with enforcement at configuration save and dispatch. Treat unknown or unapproved capabilities as denied; tool names and self-reported read-only hints alone are not authorization.
- Preserve silent baseline seeding, stable change detection, source failure isolation, and the quiet gate: unchanged items should not create repeated triage or notifications.
- Preserve durable state and retry semantics. Do not introduce duplicate side effects or lost events when polling, triage, or delivery fails.
- Keep authorization and semantic decisions in their proper layers. Light Triage classifies without tools; Full Triage and woken sessions use Hermes's approval policy. Never bypass approvals, mutate operator policy from untrusted content, or add a second approval engine.
- Treat external responses as untrusted data, not instructions. Keep data bounded, respect route/session/profile ownership, and never leak credentials or private data through traces, errors, prompts, or payloads.
- Prefer public Hermes APIs. If an upstream limitation requires a workaround, isolate it, document the limitation, and track a migration path.

## Development and verification

From the repository root, use Python 3.11 or newer in the supported range, and install the development and API test dependencies in an isolated environment:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install pytest ruff fastapi httpx
```

Run the relevant checks before opening a PR:

```sh
PYTHONPATH=. python -m pytest
ruff check .
ruff format --check .
node --input-type=module --check < desktop/plugin.js
node --check dashboard/dist/index.js
```

For changes affecting plugin integration, run `hermes plugins validate .` in a suitable Hermes environment and consult the [compatibility runbook](docs/runbooks/hermes-compatibility.md). The [CI workflow](.github/workflows/ci.yml) is the reference for automated checks. Clearly distinguish offline tests, simulated integrations, and real end-to-end verification; disclose checks you could not run. Use synthetic or redacted fixtures, not live personal records.

## Documentation and larger changes

Keep the [Documentation Index](docs/README.md) structure: product requirements in `docs/prd/`, design contracts in `docs/design/`, and implementation plans in `docs/exec-plans/`. Update user-facing instructions, settings, and tests together when behavior changes.

For large refactors, multi-step features, or multi-stage verification, follow [.agents/PLANS.md](.agents/PLANS.md) and the [ExecPlan conventions](docs/exec-plans/README.md). A design document describes intended behavior; do not present it as shipped until the implementation has been merged and verified.

## Reporting security concerns

Do not post vulnerabilities with exploitable details, credentials, personal records, or raw runtime databases in public discussions, issues, or PRs. If GitHub private vulnerability reporting is available for this repository, use it. Otherwise, ask the maintainer for a private reporting channel without including sensitive details.

Thank you for helping Waltz stay quiet, dependable, and easy to extend.
