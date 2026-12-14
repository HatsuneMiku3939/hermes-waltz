# Execution Plans

Multi-step implementation work is tracked as self-contained execution plans (ExecPlans).

- [`active/`](active/README.md): Plans currently in progress.
- [`completed/`](completed/README.md): Plans whose work has been merged and verified.

## Naming Convention

To avoid numbering collisions across parallel open-source contributions, do not use sequential prefixes (`001-`, `002-`):

- Active plans: `docs/exec-plans/active/<topic-slug>.md` (e.g., `v01-mvp.md`, `linear-source-adapter.md`).
- Completed plans: move to `docs/exec-plans/completed/YYYY-MM-<topic-slug>.md` using the completion month (e.g., `2026-12-v01-mvp.md`).
