# Coding Conventions

This document defines the project-specific coding rules for `hermes-waltz`. Automated tool configs in [`pyproject.toml`](../pyproject.toml) and [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) remain the source of truth for formatting, linting, and type-checking rules.

## Automated Checks

Run all local checks before opening a PR:

```sh
make check
```

`make check` runs these targets in order:

- `make lint`: `ruff check .` and `ruff format --check .`
- `make typecheck`: `mypy` (configured with `strict = true` for `__init__.py`, `waltz/`, `dashboard/`, and `compat/`)
- `make js-check`: `desktop/plugin.js` ESM syntax, bundle drift check (`node scripts/build_desktop_plugin.mjs --check`), `desktop/tests/*.test.mjs`, and `dashboard/dist/index.js` syntax
- `make test`: `python3 -m pytest`

When changing plugin registration, manifest fields, or Hermes integration, also run `hermes plugins validate .`.

## Architecture and Import Boundaries

Follow the boundaries defined in [`docs/design/001-architecture.md`](design/001-architecture.md):

- **Kernel purity (`waltz/kernel/`):** Keep this package pure Python and SQLite with zero `hermes_cli` or `gateway` imports. CI enforces this with an AST check. Decouple external runtime dependencies behind `Protocol` interfaces in [`waltz/kernel/ports.py`](../waltz/kernel/ports.py).
- **Adapter isolation (`waltz/hermes_adapter/`):** Place all Hermes runtime coupling here. Keep the plugin root `sys.path` bootstrap in [`__init__.py`](../__init__.py).
- **Source separation (`waltz/sources/`):** Keep read-only Inbox source adapters, mapping helpers, and source registration here.
- **No private Hermes core imports:** Avoid importing private Hermes internals across the repository. `hermes plugins validate` scans non-test files outside `waltz/` as well, including `compat/`.

## Python Conventions

- **Runtime baseline:** Target Python 3.11+ (`>=3.11,<3.15`). Start modules with `from __future__ import annotations`, use built-in generic types (`list[str]`, `dict[str, Any]`, `str | None`), and use `datetime.UTC`.
- **Strict typing:** Write complete type annotations so `mypy --strict` passes without widening types unnecessarily. Prefer `@dataclass(frozen=True)` for immutable models and `Protocol` for ports. Confine `Any` to untrusted external JSON or API boundaries.
- **Naming and visibility:** Prefix module-private helpers and constants with `_`.
- **Deterministic time:** Inject `Clock` (`now_utc()`) in kernel code instead of calling `datetime.now()` directly so scheduling and tests stay deterministic.
- **SQLite access:** Keep schema and persistence logic inside `waltz/kernel/store/`. Use parameterized queries (`?` placeholders) for all SQL statements; do not interpolate external or user values into SQL strings.
- **Formatting and suppressions:** Follow the `ruff` configuration in [`pyproject.toml`](../pyproject.toml) (100-character line length, double quotes, LF line endings). Add an inline reason whenever you suppress a lint or type check (for example, `# noqa: E402` after `sys.path` bootstrap in `__init__.py`).

## JavaScript and UI Conventions (`desktop/`, `dashboard/`)

- **Edit modular sources only:** Do not edit `desktop/plugin.js` directly. Edit modules under `desktop/src/` and rebuild with `node scripts/build_desktop_plugin.mjs`. CI runs `node scripts/build_desktop_plugin.mjs --check` to catch drift.
- **Register new modules:** Add every new `desktop/src/**/*.mjs` file to `MODULE_ORDER` in [`scripts/build_desktop_plugin.mjs`](../scripts/build_desktop_plugin.mjs).
- **Bundler-compatible imports:** Use plain named imports without aliases (`import { Foo } from './bar.mjs'`). The zero-dependency concatenation bundler strips top-level imports verbatim and does not rewrite aliases.
- **Zero-transpile ESM:** Import only the three allowed external specifiers (`@hermes/plugin-sdk`, `react`, `react/jsx-runtime`) and call `jsx()` or `jsxs()` directly without JSX syntax.
- **Theme compliance:** Do not hardcode hex (`#...`) or `rgb()`/`rgba()` color literals in `desktop/plugin.js`. Use Hermes CSS theme variables.
- **Legacy dashboard check:** Verify `dashboard/dist/index.js` with `node --check dashboard/dist/index.js` when touching dashboard frontend assets.

## Security and Data Hygiene

- **Untrusted external data:** Treat all fetched Inbox, calendar, task, and connector payloads as untrusted input. Sanitize and bound text before inserting it into briefs, logs, or UI elements.
- **Read-only polling and single approval layer:** Keep background polling read-only, keep unchanged items quiet, and let Hermes own channel approvals and session policy.
- **Public repository hygiene:** Do not commit secrets, personal tokens, raw email or calendar dumps, private host paths, or local SQLite databases (`waltz.db`). Keep personal data out of tests, logs, and fixtures.

## Testing Conventions

- **Mirror source layout:** Place Python tests under `tests/` matching the package structure (`tests/waltz/kernel/`, `tests/waltz/hermes_adapter/`, `tests/waltz/sources/`, `tests/dashboard/`, `tests/compat/`).
- **Offline and deterministic:** Unit tests must run offline without live credentials or network calls. Use `tmp_path` for SQLite databases and stub or fake ports for external services.
- **Check skipped tests:** Run `python3 -m pytest -rs` when verifying changes so skipped optional-dependency tests stay visible.
- **Desktop JS tests:** Add UI logic and compliance tests under `desktop/tests/*.test.mjs` and run them with `node --test`.

## Documentation, Comments, and Commits

- Write all repository documentation, source code comments, commit messages, and PR descriptions in English.
- Keep product requirements (`docs/prd/`), technical design (`docs/design/`), and execution plans (`docs/exec-plans/`) separated per [`docs/README.md`](README.md).
- Fill out pull request descriptions according to [`.github/PULL_REQUEST_TEMPLATE.md`](../.github/PULL_REQUEST_TEMPLATE.md).
