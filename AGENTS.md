# Hermes Waltz Repository Guidelines

- Write all repository documentation (`README.md`, PRDs, design documents, execution plans, runbooks), source code comments, and commit messages in English.
- Keep public showcase copy under `site/` user-facing: describe what the user asks for and sees, and omit internal tool names (`waltz_*`), config keys, database details, and implementation mechanics.
- Consult the [Documentation Index](docs/README.md) to keep product requirements (`docs/prd/`), technical design (`docs/design/`), and execution plans (`docs/exec-plans/`) cleanly separated. Design documents describe intended behavior and do not by themselves represent completed implementation.
- Preserve the architectural boundary defined in [`docs/design/001-architecture.md`](docs/design/001-architecture.md): `waltz/kernel/` must remain pure Python + SQLite with zero imports from `hermes_cli` or `gateway`. Isolate all Hermes runtime coupling inside `waltz/hermes_adapter/` and keep customizable Inbox sources under `waltz/sources/`.
- Follow the project coding conventions in [`docs/coding-conventions.md`](docs/coding-conventions.md).
- Write pull request bodies according to [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md).
- Never commit secrets, personal tokens, raw personal email/calendar dumps, or local SQLite runtime databases.

## ExecPlan Guidelines

Track large refactors, multi-step features, and multi-stage verification work as ExecPlans.

Before authoring or executing an ExecPlan, read and follow [`.agents/PLANS.md`](.agents/PLANS.md). Avoid sequential numbering so parallel contributions do not collide: keep in-progress plans at `docs/exec-plans/active/<topic-slug>.md`, and move them to `docs/exec-plans/completed/YYYY-MM-<topic-slug>.md` once the work is merged and verified. Authoring a plan does not grant permission to commit, push, merge, or publish.

Every ExecPlan must be self-contained so a contributor can resume without prior conversation context. Specify observable acceptance criteria, exact working directories and verification commands, and expected outputs, and always keep these required sections up to date:

- `Progress`
- `Surprises & Discoveries`
- `Decision Log`
- `Outcomes & Retrospective`
