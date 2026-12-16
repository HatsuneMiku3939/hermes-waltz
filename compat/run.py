#!/usr/bin/env python3
"""Reproducible CLI entry point for the Hermes Waltz upstream compatibility suite.

Usage example against an explicitly provisioned Hermes v1.0.4 checkout and PM venv:

    /path/to/test-venv104/bin/python compat/run.py \
      --hermes-src /path/to/hermes104 \
      --hermes-python /path/to/test-venv104/bin/python \
      --ollama-models /path/to/ollama-models \
      --ollama-model qwen3:4b-instruct
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from compat.harness import (  # noqa: E402
    DEFAULT_OLLAMA_CONTEXT_LENGTH,
    DEFAULT_OLLAMA_MODEL,
    PreflightError,
    build_clean_env,
    create_run_root,
    resolve_ollama_bin,
    validate_hermes_source_checkout,
    verify_hermes_python_preflight,
)

SUITE_FILES: dict[str, list[str]] = {
    "all": [
        "compat/test_01_plugin_lifecycle.py",
        "compat/test_02_connector_dispatch.py",
        "compat/test_03_gateway_injection.py",
        "compat/test_04_wake_silence_timers.py",
        "compat/test_05_ollama_triage.py",
        "compat/test_06_webapp_gate.py",
    ],
    "vertical": [
        "compat/test_01_plugin_lifecycle.py",
        "compat/test_05_ollama_triage.py",
    ],
    "core": [
        "compat/test_01_plugin_lifecycle.py",
        "compat/test_02_connector_dispatch.py",
        "compat/test_03_gateway_injection.py",
        "compat/test_04_wake_silence_timers.py",
        "compat/test_05_ollama_triage.py",
    ],
    "webapp": [
        "compat/test_06_webapp_gate.py",
    ],
}


def _preflight_check(
    *,
    hermes_src: Path,
    hermes_python: Path,
    hermes_tag: str,
    ollama_bin: str,
    check_ollama: bool,
) -> dict[str, Any]:
    commit, tag = validate_hermes_source_checkout(hermes_src, expected_tag=hermes_tag)
    resolved_src = hermes_src.resolve()
    py_preflight = verify_hermes_python_preflight(
        hermes_src=resolved_src,
        hermes_python=hermes_python,
        waltz_repo=REPO_ROOT,
    )

    resolved_ollama = ""
    if check_ollama:
        resolved_ollama = resolve_ollama_bin(ollama_bin)

    return {
        "hermes_src": str(resolved_src),
        "hermes_commit": commit,
        "hermes_tag": tag,
        "hermes_python": str(hermes_python),
        "python_and_pytest": py_preflight["python_and_pytest"],
        "hermes_cli_origin": py_preflight["hermes_cli_origin"],
        "ollama_bin": resolved_ollama,
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the opt-in Hermes Waltz compatibility suite against a pinned Hermes release."
    )
    parser.add_argument(
        "--hermes-src",
        required=True,
        help="Path to the pinned upstream Hermes source checkout (e.g., v1.0.4).",
    )
    parser.add_argument(
        "--hermes-python",
        required=True,
        help="Path to the matching PM-built Python test interpreter.",
    )
    parser.add_argument(
        "--hermes-tag",
        default="",
        help=(
            "Optional expected upstream release tag (e.g., v1.0.4). Verified against the "
            "peeled commit SHA of --hermes-src HEAD."
        ),
    )
    parser.add_argument(
        "--suite",
        choices=sorted(SUITE_FILES.keys()),
        default="all",
        help="Suite slice to execute (default: all).",
    )
    parser.add_argument(
        "--ollama-models",
        default="",
        help="Scratch cache directory for Ollama models (OLLAMA_MODELS).",
    )
    parser.add_argument(
        "--ollama-model",
        default=DEFAULT_OLLAMA_MODEL,
        help=f"Local Ollama model tag (default: {DEFAULT_OLLAMA_MODEL}).",
    )
    parser.add_argument(
        "--ollama-bin",
        default="ollama",
        help="Ollama CLI binary name or absolute path (default: ollama).",
    )
    parser.add_argument(
        "--ollama-context-length",
        type=int,
        default=DEFAULT_OLLAMA_CONTEXT_LENGTH,
        help=f"OLLAMA_CONTEXT_LENGTH for loopback server (default: {DEFAULT_OLLAMA_CONTEXT_LENGTH}).",
    )
    parser.add_argument(
        "--ollama-kv-cache-type",
        default="",
        help="Optional OLLAMA_KV_CACHE_TYPE (e.g. q8_0) for quantized KV cache.",
    )
    parser.add_argument(
        "--skip-pull",
        action="store_true",
        help="Fail preflight if --ollama-model is not already cached locally.",
    )
    parser.add_argument(
        "--workdir",
        default="",
        help="Working directory for isolated test runs and compat-report.json.",
    )
    parser.add_argument(
        "--json-out",
        default="",
        help="Optional explicit path for structured JSON compatibility report.",
    )
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="Only run preflight verification without executing pytest.",
    )
    parser.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="Optional extra arguments forwarded to pytest after '--'.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    # Preserve raw path so validate_hermes_source_checkout rejects symlinked roots.
    raw_hermes_src = Path(os.path.abspath(args.hermes_src))
    # Preserve symlink path for venv interpreters so Python locates pyvenv.cfg.
    hermes_python = Path(os.path.abspath(args.hermes_python))
    needs_ollama = args.suite in {"all", "vertical", "core"}

    try:
        preflight = _preflight_check(
            hermes_src=raw_hermes_src,
            hermes_python=hermes_python,
            hermes_tag=args.hermes_tag,
            ollama_bin=args.ollama_bin,
            check_ollama=needs_ollama,
        )
    except PreflightError as exc:
        print(f"[PREFLIGHT_ERROR] {exc}", file=sys.stderr)
        return 2

    hermes_src = Path(preflight["hermes_src"])

    print("=== Hermes Waltz Compatibility Preflight ===")
    print(json.dumps(preflight, indent=2, sort_keys=True))
    if args.preflight_only:
        return 0

    expected_files = SUITE_FILES[args.suite]
    missing_files = [f for f in expected_files if not (REPO_ROOT / f).is_file()]
    if missing_files:
        print(
            f"[PREFLIGHT_ERROR] Suite {args.suite!r} is missing required test file(s): "
            f"{', '.join(missing_files)}",
            file=sys.stderr,
        )
        return 2
    selected_files = list(expected_files)

    temp_ctx: tempfile.TemporaryDirectory[str] | None = None
    if args.workdir:
        workdir = Path(args.workdir).resolve()
        workdir.mkdir(parents=True, exist_ok=True)
    else:
        temp_ctx = tempfile.TemporaryDirectory(prefix="waltz-compat-run-")
        workdir = Path(temp_ctx.name)

    try:
        run_root = create_run_root(workdir)
        report_json = (
            Path(args.json_out).resolve() if args.json_out else run_root / "compat-report.json"
        )
        ollama_models = (
            Path(args.ollama_models).resolve() if args.ollama_models else workdir / "ollama-models"
        )

        extra_env = {
            "WALTZ_COMPAT_HERMES_SRC": str(hermes_src),
            "WALTZ_COMPAT_HERMES_PYTHON": str(hermes_python),
            "WALTZ_COMPAT_HERMES_TAG": preflight["hermes_tag"],
            "WALTZ_COMPAT_OLLAMA_MODELS": str(ollama_models),
            "WALTZ_COMPAT_OLLAMA_MODEL": args.ollama_model,
            "WALTZ_COMPAT_OLLAMA_BIN": preflight["ollama_bin"] or args.ollama_bin,
            "WALTZ_COMPAT_OLLAMA_CONTEXT_LENGTH": str(args.ollama_context_length),
            "WALTZ_COMPAT_OLLAMA_KV_CACHE_TYPE": args.ollama_kv_cache_type,
            "WALTZ_COMPAT_OLLAMA_SKIP_PULL": "1" if args.skip_pull else "0",
            "WALTZ_COMPAT_WORKDIR": str(run_root),
            "WALTZ_COMPAT_REPORT_JSON": str(report_json),
        }

        clean_env = build_clean_env(
            home_dir=run_root / "pytest-home",
            hermes_home=run_root / "pytest-hermes-home",
            hermes_src=hermes_src,
            waltz_repo=REPO_ROOT,
            extra=extra_env,
        )
        # Preserve PATH only to locate node if available for optional JS syntax check in webapp gate.
        node_dir = Path(os.environ.get("NVM_BIN", ""))
        if node_dir.is_dir():
            clean_env["PATH"] = f"{node_dir}{os.pathsep}{clean_env['PATH']}"

        extra_pytest = [a for a in args.pytest_args if a != "--"]
        cmd = [
            str(hermes_python),
            "-s",
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-v",
            "-ra",
            *selected_files,
            *extra_pytest,
        ]
        print("\n=== Running Compatibility Suite ===")
        print("Command:", " ".join(cmd))
        t0 = time.monotonic()
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), env=clean_env, check=False)
        elapsed = time.monotonic() - t0

        print(f"\n=== Compatibility Run Finished (exit={proc.returncode}, {elapsed:.2f}s) ===")
        if report_json.is_file():
            print(f"Evidence report: {report_json}")
            try:
                summary = json.loads(report_json.read_text(encoding="utf-8"))
                if summary.get("summary"):
                    print("Test summary:", json.dumps(summary["summary"], sort_keys=True))
                if summary.get("ollama_model"):
                    print("Ollama model:", json.dumps(summary["ollama_model"], sort_keys=True))
                if summary.get("preflight_error"):
                    print("Preflight error:", summary["preflight_error"])
            except Exception:
                pass
        return int(proc.returncode)
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
