---
name: release
description: Maintainer-only release workflow for Hermes Waltz (changelog extraction, manifest version bump and sync check, pre-release gate verification, release PR, tagging, and GitHub Release publishing).
---

# Hermes Waltz Maintainer Release Skill

Use this skill only for repository maintainer releases. It lives under `.agents/skills/release/` so it stays isolated from the operator-distributed plugin skill in `skills/hermes-waltz/`.

## Authoritative Procedure

Read `docs/runbooks/release.md` first and treat it as the single source of truth for versioning rules, manifest sync targets, pre-release gates, tagging commands, and rollback steps. Do not duplicate or diverge from that runbook.

## Workflow

1. **Resolve target version and base ref**:
   - Confirm the target three-part semver `X.Y.Z` (e.g. `0.16.0`).
   - Find the previous release tag with `git describe --tags --abbrev=0`.
   - If no git tags exist yet, locate the commit that introduced the latest `CHANGELOG.md` heading (or use the maintainer-specified base ref) and use `<base>..HEAD` for changelog extraction.
2. **Draft `CHANGELOG.md`**:
   - Inspect `git log <base>..HEAD --oneline` and summarize user-visible changes under `## [X.Y.Z] — YYYY-MM-DD` (`Added`, `Changed`, `Fixed`), referencing public GitHub PR numbers where helpful.
   - Keep prose plain and direct. Never include private ticket IDs, credentials, personal data, or local host paths.
3. **Sync version manifests and install docs**:
   - Update `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json` to `X.Y.Z`.
   - Review and update install instructions in `README.md` (`## Installation and Quick Start`) and `site/build.mjs` (`installCmd` and requirements text) when the release changes the recommended install command, pinned release tag, or `requires_hermes` version.
   - Run the version-sync verification snippet from `docs/runbooks/release.md` (using `.venv/bin/python` or Python 3.11+).
4. **Run pre-release gates**:
   - Run `make check`, `pytest -rs`, and `node site/build.mjs` (using the worktree `.venv` when present).
   - Run `hermes plugins validate .` if `hermes` is installed locally; otherwise verify it through CI `compat-e2e`.
   - Check whether `docs/hermes-compatibility-matrix.md` needs a new row for recently tested Hermes Agent releases.
5. **Merge and publish**:
   - Open the release PR (`chore/release-vX.Y.Z`), verify all CI checks (including `compat-e2e`) pass green, and merge with a merge commit (`gh pr merge --merge`).
   - Fast-forward local `master` to `origin/master`, create and push annotated tag `vX.Y.Z`, and publish the GitHub Release via `gh release create` using the `CHANGELOG.md` section as release notes.
   - Report the published release URL, tag commit, and gate results to the maintainer.
