# Verify Waltz against a Hermes release

Run this opt-in Linux compatibility suite before upgrading Hermes. Use a fresh, clean disposable checkout and runtime, not an installed Hermes or its profile. By default (`--ollama-backend fake`), the suite starts and stops its own deterministic loopback fake Ollama HTTP fixture (requiring no `ollama` binary or model cache); `--ollama-backend real` opts into an isolated loopback `ollama serve` process for real local inference. In both modes, Full Triage deliberately owns any disposable sessions-only gateway it requires. The suite uses fresh test homes, synthetic data, and local substitutes for Google and Discord; it never runs global `hermes gateway stop`, restarts an installed Hermes, or uses live service credentials.

**Clean environment vs. OS sandbox:** Running with `env -i`, isolated `HOME`/`HERMES_HOME`, `PYTHONNOUSERSITE=1`, and a clean checkout check provides **process and state isolation** so trusted tests do not accidentally read live profiles or checkout `.env` files. It is **not** an operating-system sandbox (such as a container, VM, or kernel-enforced filesystem/network jail): code executed during tests still runs with your OS user privileges. Only run trusted upstream releases and models, or run inside a real OS sandbox when evaluating untrusted inputs.

## Prepare the pinned runtime

From a Waltz checkout, set up a private scratch directory with sufficient disk space for Hermes tooling (and roughly 2.5 GB extra only if you plan to opt into `--ollama-backend real` with a local Ollama CLI installed beforehand). For the optional sidebar JavaScript syntax check, have Node available (set `NVM_BIN` to the directory containing the Node executable if it is not on the standard system path).

```bash
umask 077
lab=$(mktemp -d "${TMPDIR:-/tmp}/waltz-compat.XXXXXXXX")
tag=v1.0.5
mkdir -p "$lab/home" "$lab/hermes-home" "$lab/tmp"
git clone --depth 1 --branch "$tag" https://github.com/NousResearch/hermes-agent.git "$lab/hermes"
(
  cd "$lab/hermes"
  env -i HOME="$lab/home" HERMES_HOME="$lab/hermes-home" HERMES_RUNTIME_DIR="$lab/runtime" TMPDIR="$lab/tmp" PATH=/usr/local/bin:/usr/bin:/bin \
    bash -c 'source ./activate && python -m pm.build_env --source . --out "$1" --group dev --group test' _ "$lab/test-venv"
)
```

## Run the smoke checks first

From the Waltz checkout root, enforce the same clean-checkout and sanitized-interpreter boundary guard that `compat/run.py` enforces (Hermes CLI loads `PROJECT_ROOT/.env` at import time if present, even when gitignored), then run `plugins validate`, `plugins doctor --ci`, and the registry probe in Doctor's temporary, network-blocked runtime. This stage needs neither Ollama nor a running gateway. The dedicated smoke profile is separate from the integration suite's profiles.

```bash
(
  set -eu
  waltz=$PWD
  mkdir -p "$lab/smoke/home" "$lab/smoke/hermes-home" "$lab/smoke/tmp"
  test ! -L "$lab/hermes" && test -d "$lab/hermes"
  cd "$lab/hermes"
  # Clean disposable checkout boundary guard (equivalent to compat/run.py preflight):
  test "$(git rev-parse --show-toplevel)" = "$(pwd -P)"
  test "$(git rev-parse HEAD)" = "$(git rev-parse "refs/tags/$tag^{commit}")"
  test -z "$(git status --porcelain=v1 --untracked-files=all)"
  for f in .env .op.env .env.local .env.development .env.development.local .env.test .env.test.local .env.production .env.production.local; do
    test ! -e "$f" && test ! -L "$f"
  done
  test -z "$(find . -path ./.git -prune -o -type l -print)"
  smoke_python() {
    env -i HOME="$lab/smoke/home" HERMES_HOME="$lab/smoke/hermes-home" \
      HERMES_RUNTIME_DIR="$lab/runtime" TMPDIR="$lab/smoke/tmp" \
      HERMES_DISABLE_LAZY_INSTALLS=1 HERMES_ENABLE_PROJECT_PLUGINS=0 \
      PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
      PYTHONPATH="$lab/hermes" \
      PATH=/usr/local/bin:/usr/bin:/bin "$lab/test-venv/bin/python" -s "$@"
  }
  # Confirm hermes_cli resolves strictly inside $lab/hermes (no fallback to an installed Hermes).
  smoke_python - "$lab/hermes" <<'PY'
import importlib.util, pathlib, sys
expected = pathlib.Path(sys.argv[1]).resolve()
spec = importlib.util.find_spec("hermes_cli.main")
assert spec and spec.origin and pathlib.Path(spec.origin).resolve().is_relative_to(expected), spec
PY
  smoke_python -m hermes_cli.main --version
  smoke_python -m hermes_cli.main plugins validate "$waltz"
  smoke_python -m hermes_cli.main plugins doctor --ci "$waltz"
  smoke_python - "$waltz" <<'PY'
import json
import sys
from pathlib import Path

from gateway.session_context import clear_session_vars, set_session_vars
from hermes_cli.plugin_dev import _doctor_runtime
from tools.registry import registry

route = {"route_id": "compatibility-smoke"}
session_key = "agent:main:discord:dm:compatibility-smoke"


def call(name, **args):
    result = registry.dispatch(name, {**route, **args})
    if isinstance(result, str):
        result = json.loads(result)
    assert result.get("ok"), (name, result)
    return result


with _doctor_runtime(Path(sys.argv[1])):
    tokens = set_session_vars(session_key=session_key, cwd=str(Path.cwd()))
    try:
        bound = call("waltz_bind", sources=[], daily_brief_enabled=False)
        assert bound["session_key"] == session_key, bound
        wake = call("waltz_wake_now")
        assert wake["decision"] == "SILENT", wake
        timer = call("waltz_followup", title="Compatibility check", delay_minutes=30)
        status = call("waltz_status")
        assert timer["timer_id"] in {item["id"] for item in status["active_timers"]}, status
    finally:
        clear_session_vars(tokens)

print("Waltz smoke passed: bind, manual quiet wake, and follow-up read-back")
PY
)
```

Expect validation and Doctor to pass, Doctor to report six tools, and the final `Waltz smoke passed` line. Investigate a failure before starting Ollama. The registry probe uses Hermes' private Doctor test helper; if that helper changes, distinguish a broken probe from a plugin failure. A smoke pass is not a full-suite pass.

## Run the integration suite

From the Waltz checkout root, run the default deterministic suite (no Ollama binary or model download required):

```bash
"$lab/test-venv/bin/python" compat/run.py \
  --hermes-src "$lab/hermes" --hermes-python "$lab/test-venv/bin/python" \
  --hermes-tag "$tag" --suite all \
  --workdir "$lab/results"
```

The default `--ollama-backend fake` mode runs Light and Full Triage against an in-process loopback fake Ollama HTTP endpoint on an ephemeral `127.0.0.1` port. It exercises real Hermes `ctx.llm.complete_structured`, real `hermes chat --oneshot -Q`, the real `tool_call` bridge (or direct `waltz_record_triage` when offered directly), real `waltz_record_triage` SQLite ledger writes, and verified tool-result turns without model nondeterminism. Real-only runtime flags (`--ollama-bin`, `--ollama-models`, `--ollama-kv-cache-type`, `--skip-pull`) are rejected in `fake` mode.

To opt into real local Ollama inference instead, pass `--ollama-backend real`:

```bash
"$lab/test-venv/bin/python" compat/run.py \
  --hermes-src "$lab/hermes" --hermes-python "$lab/test-venv/bin/python" \
  --hermes-tag "$tag" --suite all \
  --ollama-backend real \
  --ollama-model qwen3:4b-instruct --ollama-models "$lab/models" \
  --ollama-context-length 65536 --ollama-kv-cache-type q8_0 \
  --workdir "$lab/results"
```

In `real` mode, the first run pulls the model if it is missing. Add `--skip-pull` to require a warmed cache and prevent pulls. When comparing Hermes releases under real inference, use the same Ollama binary, model digest, context, and cache settings. On Hermes v1.0.4 and later, a runtime context below 64,000 is rejected before a tool-calling turn; the 65,536 setting applies to both Hermes and Ollama (and is advertised by the fake fixture as well). CPU-only real Full Triage can take several minutes. A local model or inference timeout is not by itself evidence of a Hermes regression.

Before invoking Python or Hermes, `compat/run.py` enforces a clean disposable checkout boundary on `--hermes-src` (verifying git root, tag-to-HEAD commit match, clean working tree with no dirty or untracked files, no ignored `.env`/`.op.env` or unexpected ignored files, and no symlinks breaking the checkout boundary) and probes `--hermes-python` inside a sanitized environment (`-s`, `PYTHONNOUSERSITE=1`, isolated temporary `HOME`/`HERMES_HOME`) to confirm it does not fall back to an installed or mismatched Hermes. With `--workdir`, each run creates a collision-free private `run-*` directory containing `compat-report.json` (recording pytest `setup`/`call`/`teardown` outcomes and summary counts separately from supplemental evidence) and the Ollama log. An exit code of zero means the selected pytest tests passed; `[PREFLIGHT_ERROR]` identifies setup or boundary-validation failures. Use `--suite vertical` for lifecycle and triage, `--suite core` for all backend cases, or `--suite webapp` for Webapp only. Use `-- --tb=short` to shorten pytest tracebacks.

## What a pass proves

The backend suite checks real plugin lifecycle and binding, background connector dispatch with synthetic provider responses, proactive gateway admission and recording-channel delivery, quiet polls and durable one-shot timers, and Light and Full triage (deterministic fake loopback Ollama by default, or real local Ollama with `--ollama-backend real`). `compat-report.json` records `ollama_backend` and `real_inference` so fake scenario coverage is always kept distinct from real model inference and never claims model quality or performance. Full triage deliberately starts and owns a disposable-profile `gateway run --quiet --sessions-only` child so `hermes chat --oneshot` does not leave an unmanaged detached `--idle-exit` daemon behind; teardown stops only the disposable profile's gateway (with exact PID/`HERMES_HOME`/interpreter/cwd verification as a safety net, even after CLI or model failure) and verifies no lab process, control socket, lock, or loopback listener remains. Full triage must write its decision via `waltz_record_triage`; the test rejects stdout JSON fallback. The Webapp gate exercises mounted APIs and sidebar plugin discovery/serving, not browser rendering. Actual Gmail/Calendar accounts, Discord traffic, and production upgrade acceptance are outside this suite.

See [tested Hermes Agent versions](../hermes-compatibility-matrix.md) for recorded baselines and their coverage. Update that record after verifying a release.
