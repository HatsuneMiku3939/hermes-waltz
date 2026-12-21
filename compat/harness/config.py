"""Compatibility run configuration, constants, and utility helpers."""

from __future__ import annotations

import os
import re
import socket
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

WALTZ_REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_OLLAMA_MODEL = "qwen3:4b-instruct"
DEFAULT_OLLAMA_CONTEXT_LENGTH = 65536
OLLAMA_BACKEND_FAKE = "fake"
OLLAMA_BACKEND_REAL = "real"
VALID_OLLAMA_BACKENDS = frozenset({OLLAMA_BACKEND_FAKE, OLLAMA_BACKEND_REAL})
_SEMVER_RELEASE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+$")

# Environment variables intentionally scrubbed so live credentials or user profiles
# can never leak into compatibility tests.
_STRIPPED_ENV_PREFIXES = (
    "HERMES_",
    "OPENAI_",
    "OPENROUTER_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_",
    "DISCORD_",
    "TELEGRAM_",
    "SLACK_",
    "NOUS_",
    "OLLAMA_",
    "HF_",
    "FAL_",
    "KIMI_",
    "GLM_",
    "MINIMAX_",
    "DEEPINFRA_",
    "NVIDIA_",
    "XIAOMI_",
    "ARCEE",
    "AZURE_",
    "AWS_",
)

_SAFE_PASSTHROUGH_VARS = (
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "USER",
    "LOGNAME",
)


class PreflightError(RuntimeError):
    """Raised when required pinned inputs or local Ollama preflight fail.

    Kept distinct from compatibility assertion failures so operators can tell
    environment/model setup issues apart from Hermes-Waltz boundary regressions.
    """


@dataclass(frozen=True)
class CompatConfig:
    """Explicitly provisioned inputs for a compatibility test run."""

    hermes_src: Path
    hermes_python: Path
    waltz_repo: Path = WALTZ_REPO_ROOT
    ollama_backend: str = OLLAMA_BACKEND_FAKE
    ollama_models_dir: Path | None = None
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    ollama_bin: str = "ollama"
    ollama_context_length: int = DEFAULT_OLLAMA_CONTEXT_LENGTH
    ollama_kv_cache_type: str = ""
    ollama_skip_pull: bool = False
    ollama_pull_timeout_sec: float = 300.0
    ollama_ready_timeout_sec: float = 30.0
    workdir: Path | None = None
    hermes_commit: str = ""
    hermes_tag: str = ""

    @classmethod
    def from_env(cls) -> CompatConfig:
        raw_src = os.environ.get("WALTZ_COMPAT_HERMES_SRC", "").strip()
        raw_py = os.environ.get("WALTZ_COMPAT_HERMES_PYTHON", "").strip()
        if not raw_src or not raw_py:
            raise PreflightError(
                "Missing explicit pinned upstream inputs. Set WALTZ_COMPAT_HERMES_SRC and "
                "WALTZ_COMPAT_HERMES_PYTHON, or run via `python compat/run.py --hermes-src ... "
                "--hermes-python ...`. Live/PATH-selected Hermes is intentionally disallowed."
            )
        raw_src_path = Path(os.path.abspath(raw_src))
        # Preserve symlink path for venv interpreters so Python finds pyvenv.cfg.
        hermes_python = Path(os.path.abspath(raw_py))
        if not hermes_python.is_file() or not os.access(hermes_python, os.X_OK):
            raise PreflightError(f"Invalid --hermes-python ({hermes_python}): executable not found")

        raw_models = os.environ.get("WALTZ_COMPAT_OLLAMA_MODELS", "").strip()
        ollama_models_dir = Path(raw_models).resolve() if raw_models else None
        raw_workdir = os.environ.get("WALTZ_COMPAT_WORKDIR", "").strip()
        workdir = Path(raw_workdir).resolve() if raw_workdir else None
        raw_ctx = os.environ.get("WALTZ_COMPAT_OLLAMA_CONTEXT_LENGTH", "").strip()
        ctx_len = int(raw_ctx) if raw_ctx else DEFAULT_OLLAMA_CONTEXT_LENGTH
        ollama_backend = (
            os.environ.get("WALTZ_COMPAT_OLLAMA_BACKEND", OLLAMA_BACKEND_FAKE).strip().lower()
            or OLLAMA_BACKEND_FAKE
        )
        if ollama_backend not in VALID_OLLAMA_BACKENDS:
            raise PreflightError(
                f"Invalid WALTZ_COMPAT_OLLAMA_BACKEND={ollama_backend!r}: "
                f"expected one of {sorted(VALID_OLLAMA_BACKENDS)}"
            )

        from compat.harness.preflight import validate_hermes_source_checkout

        expected_tag = os.environ.get("WALTZ_COMPAT_HERMES_TAG", "").strip()
        commit, tag = validate_hermes_source_checkout(raw_src_path, expected_tag=expected_tag)
        hermes_src = raw_src_path.resolve()

        return cls(
            hermes_src=hermes_src,
            hermes_python=hermes_python,
            waltz_repo=WALTZ_REPO_ROOT,
            ollama_backend=ollama_backend,
            ollama_models_dir=ollama_models_dir,
            ollama_model=os.environ.get("WALTZ_COMPAT_OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip()
            or DEFAULT_OLLAMA_MODEL,
            ollama_bin=os.environ.get("WALTZ_COMPAT_OLLAMA_BIN", "ollama").strip() or "ollama",
            ollama_context_length=ctx_len,
            ollama_kv_cache_type=os.environ.get("WALTZ_COMPAT_OLLAMA_KV_CACHE_TYPE", "").strip(),
            ollama_skip_pull=os.environ.get("WALTZ_COMPAT_OLLAMA_SKIP_PULL", "").strip().lower()
            in {"1", "true", "yes"},
            ollama_pull_timeout_sec=float(
                os.environ.get("WALTZ_COMPAT_OLLAMA_PULL_TIMEOUT", "300")
            ),
            ollama_ready_timeout_sec=float(
                os.environ.get("WALTZ_COMPAT_OLLAMA_READY_TIMEOUT", "30")
            ),
            workdir=workdir,
            hermes_commit=commit,
            hermes_tag=tag,
        )


def create_run_root(workdir: Path) -> Path:
    """Create a collision-free, private (0700) ``run-*`` directory under ``workdir``."""
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time()))
    created = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=str(workdir)))
    return created


def find_free_loopback_port() -> int:
    """Bind an ephemeral TCP port on 127.0.0.1 and return its port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
