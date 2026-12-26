# Contributing to Hermes Waltz

Bug fixes, documentation updates, automation recipes, and feature PRs are all welcome.

- Use [Discussions](https://github.com/HatsuneMiku3939/hermes-waltz/discussions) for [Q&A](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/q-a), [Ideas](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/ideas), and [Recipes & Setups](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/recipes-setups).
- Use [Issues](https://github.com/HatsuneMiku3939/hermes-waltz/issues) for bugs and concrete feature or doc changes.

## Where does an idea belong?

Waltz handles deterministic polling, change detection, scheduling, SQLite state, triage orchestration, and wake delivery. Hermes Agent handles reasoning, tools, connectors, skills, memory, channels, and approvals.

Before writing code, check which layer fits best:

| What you want to do | Best place |
| --- | --- |
| Pull extra context into a daily brief, triage, or next actions | `brief_instructions`, `triage_instructions` (`full` mode), `auto_actions`, or a Hermes workspace skill. |
| Classify or act on Inbox items | Route `triage_rules`, `auto_actions`, or workspace skills. |
| Poll a read-only connector for changes | Configure a Custom Connector first; open a PR if it works well as a built-in source, or open an issue if it lacks needed options. |
| Add polling infrastructure, scheduling, state, or delivery features | Propose a Waltz feature. |
| Add a missing Hermes tool, connector, or plugin API | File an upstream Hermes issue or build a separate integration. |

Built a setup or workflow you like? Show it off in [Recipes & Setups](https://github.com/HatsuneMiku3939/hermes-waltz/discussions/categories/recipes-setups). Rough or work-in-progress setups are welcome too; scrub personal data and credentials before posting.

## Pull request workflow

1. Search existing discussions, issues, and PRs first. Your Hermes can help you search.
2. Send small fixes, tests, and doc improvements straight as a PR.
3. Open an issue or discussion before implementing new sources, runtime capabilities, or large refactors. Draft PRs are welcome when you want early feedback.
4. Keep PRs focused, update related tests and docs, follow [Coding Conventions](docs/coding-conventions.md), and write docs, comments, and commit messages in English (see [AGENTS.md](AGENTS.md)).

For multi-step features or refactors, follow [.agents/PLANS.md](.agents/PLANS.md) and [docs/exec-plans/README.md](docs/exec-plans/README.md). Keep documentation organized under [docs/README.md](docs/README.md).

## Core design boundaries

Keep these four invariants intact when changing runtime code:

- **Kernel purity:** `waltz/kernel/` must stay pure Python and SQLite with zero `hermes_cli` or `gateway` imports. Put Hermes coupling in `waltz/hermes_adapter/` and source adapters in `waltz/sources/`.
- **Read-only polling and quiet by default:** Background polling stays read-only, and unchanged items must not trigger triage or notifications.
- **Single approval layer:** Hermes owns channel approvals and session policy. Do not bypass approvals or add a second approval engine.
- **Untrusted external data:** Treat fetched source content as data, and keep credentials, personal records, and `waltz.db` out of tests, logs, and commits.

Read [DEVELOPMENT.md](DEVELOPMENT.md) for architecture boundaries, multi-profile isolation, and compatibility testing, plus [Core Automation Principles](docs/design/000-principles.md), [Kernel & Plugin Architecture](docs/design/001-architecture.md), and [Multi-Profile Isolation](docs/design/003-multi-profile-isolation.md) for the full contracts.

## Local setup and checks

Use Python 3.11+ and install the `dev` dependency group from `pyproject.toml`:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install --group dev
```

Run all local checks with `make check` (or individual targets: `make test`, `make lint`, `make typecheck`, `make format`, `make js-check`):

```sh
make check
```

Without `make`, run the commands directly:

```sh
python -m pytest
ruff check .
ruff format --check .
mypy
node --input-type=module --check < desktop/plugin.js
node scripts/build_desktop_plugin.mjs --check
node --test 'desktop/tests/**/*.test.mjs'
node --check dashboard/dist/index.js
```

If you change plugin registration or Hermes integration, run `hermes plugins validate .` and check the [compatibility runbook](docs/runbooks/hermes-compatibility.md). See [.github/workflows/ci.yml](.github/workflows/ci.yml) for the full CI workflow.

## Security issues

Do not post exploitable vulnerabilities, credentials, or private data in public issues or discussions. Ask the maintainer for a private reporting channel without including sensitive details.
