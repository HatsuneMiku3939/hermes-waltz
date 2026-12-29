# Release Runbook

This runbook is the single source of truth for cutting a Hermes Waltz release. Both human maintainers and the maintainer release skill (`.agents/skills/release/SKILL.md`) follow this procedure.

## Versioning Policy

- Use standard three-part Semantic Versioning (`X.Y.Z`).
- CI enforces `^\d+\.\d+\.\d+$` on `plugin.yaml` in the `manifest` job (`.github/workflows/ci.yml`), so do not use suffixed pre-release strings in manifests.
- Tag releases as `vX.Y.Z` (annotated git tag) and publish a standard GitHub Release.

## Version Sync Targets

All four files must be updated together in the release preparation PR:

1. `plugin.yaml` (`version: "X.Y.Z"`)
2. `pyproject.toml` (`version = "X.Y.Z"`)
3. `dashboard/manifest.json` (`"version": "X.Y.Z"`)
4. `CHANGELOG.md` (`## [X.Y.Z] — YYYY-MM-DD` section at the top)

Verify version consistency across all four files before opening the release PR (requires Python 3.11+, e.g. `.venv/bin/python`):

```bash
.venv/bin/python - <<'PY'
import json, pathlib, re, sys, tomllib

plugin_text = pathlib.Path("plugin.yaml").read_text(encoding="utf-8")
m = re.search(r'^version:\s*["\']?([^\s"\']+)["\']?', plugin_text, re.MULTILINE)
v_plugin = m.group(1) if m else ""
v_pyproject = tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
v_dashboard = json.loads(pathlib.Path("dashboard/manifest.json").read_text(encoding="utf-8"))["version"]
changelog = pathlib.Path("CHANGELOG.md").read_text(encoding="utf-8")

if not re.fullmatch(r"\d+\.\d+\.\d+", v_plugin):
    sys.exit(f"Invalid semver in plugin.yaml: {v_plugin!r}")
if len({v_plugin, v_pyproject, v_dashboard}) != 1:
    sys.exit(f"Version mismatch: plugin.yaml={v_plugin}, pyproject.toml={v_pyproject}, dashboard/manifest.json={v_dashboard}")
if f"## [{v_plugin}]" not in changelog:
    sys.exit(f"Missing '## [{v_plugin}]' heading in CHANGELOG.md")

print(f"Version sync OK: {v_plugin}")
PY
```

## Pre-Release Gates

Run every gate before tagging `vX.Y.Z`:

1. **Local lint, typecheck, JS drift, and unit tests**:
   ```bash
   make check
   .venv/bin/python -m pytest -rs
   node site/build.mjs
   ```
   `make check` includes `ruff check .`, `ruff format --check .`, `mypy`, `desktop/plugin.js` syntax and drift check (`node scripts/build_desktop_plugin.mjs --check`), `desktop/tests/**/*.test.mjs`, `dashboard/dist/index.js` syntax check, and `pytest`.
2. **Hermes plugin validation (`hermes plugins validate .`)**:
   - Run `hermes plugins validate .` locally if the `hermes` CLI is installed and confirm zero errors and zero unexpected Catalog Rule 9 private-import warnings outside `KNOWN_RULE_9_SEAM_FILES` in `compat/test_01_plugin_lifecycle.py`.
   - If `hermes` is not installed locally, CI verifies this inside the `compat-e2e` job (`compat/test_01_plugin_lifecycle.py`).
3. **Compatibility and Fake-LLM E2E suite (`compat/run.py --suite all`)**:
   - Either run locally following [Hermes compatibility runbook](hermes-compatibility.md) (passing `--hermes-src` and `--hermes-python`), or confirm the `compat-e2e` matrix jobs in `.github/workflows/ci.yml` pass green on the release PR.
4. **Compatibility matrix (when applicable)**:
   - If new upstream Hermes Agent releases were tested for this release, append the observed results to [Tested Hermes Agent versions](../hermes-compatibility-matrix.md) following its recording rules.
5. **Install instructions & public docs sync**:
   - Review `README.md` (`## Installation and Quick Start`) and `site/build.mjs` (`installCmd` and minimum Hermes version text) and update them when the release changes the recommended install command, pinned tag (`vX.Y.Z`), or `requires_hermes` version. Re-run `node site/build.mjs` after editing `site/`.
6. **Public repository hygiene**:
   - Confirm `CHANGELOG.md`, release notes, and commits contain no private ticket IDs, personal data, secrets, local host paths, or runtime databases.

## Release Procedure

1. Start from a clean, up-to-date `master` and create a release branch (`chore/release-vX.Y.Z`).
2. Draft the `## [X.Y.Z] — YYYY-MM-DD` section in `CHANGELOG.md` using commits since the previous tag (`git log <prev-tag>..HEAD --oneline`), or since the last recorded `CHANGELOG.md` release commit if no git tags exist yet.
3. Bump `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json` to `X.Y.Z`, update `README.md` and `site/build.mjs` install instructions if needed, and run the version sync check above.
4. Run local pre-release gates (`make check`, `pytest -rs`, `node site/build.mjs`, and `hermes plugins validate .` when available).
5. Open a PR for `chore/release-vX.Y.Z` against `master`, wait for all CI checks (including `compat-e2e`) to pass green, and merge with a merge commit (`gh pr merge --merge`).
6. Fast-forward local `master` to `origin/master` and verify `git status` is clean on the release merge commit.
7. Create and push the annotated tag:
   ```bash
   git tag -a vX.Y.Z -m "Release vX.Y.Z"
   git push origin vX.Y.Z
   ```
8. Publish the GitHub Release using the matching `CHANGELOG.md` section as the release notes:
   ```bash
   gh release create vX.Y.Z \
     --title "vX.Y.Z" \
     --notes-file <release-notes.md>
   ```

## Rollback & Recovery

- **Tag pushed, GitHub Release not yet created**:
  Delete the remote and local tag before anyone consumes it, fix the issue on `master`, and re-tag:
  ```bash
  git push origin --delete vX.Y.Z
  git tag -d vX.Y.Z
  ```
- **GitHub Release published with a typo in release notes**:
  Edit the release notes directly (`gh release edit vX.Y.Z --notes-file <fixed-notes.md>`) without moving the tag.
- **GitHub Release published with a code or packaging defect**:
  Do not delete or move a published public tag. Fix the defect on `master` and cut a forward-fix patch release (`vX.Y.(Z+1)`).
