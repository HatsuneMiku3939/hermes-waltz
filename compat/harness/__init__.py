"""Shared isolation harness, loopback Ollama lifecycle, and Hermes profile builders."""

from __future__ import annotations

from compat.harness.config import (
    DEFAULT_OLLAMA_CONTEXT_LENGTH,
    DEFAULT_OLLAMA_MODEL,
    WALTZ_REPO_ROOT,
    CompatConfig,
    PreflightError,
    create_run_root,
    find_free_loopback_port,
)
from compat.harness.evidence import EvidenceRecorder
from compat.harness.gateway import (
    IsolatedSessionsGateway,
    assert_no_profile_gateway_running,
    find_profile_gateway_pids,
    reap_profile_gateway,
)
from compat.harness.ollama import (
    LoopbackOllamaServer,
    OllamaModelInfo,
    resolve_ollama_bin,
)
from compat.harness.preflight import (
    resolve_hermes_git_identity,
    validate_hermes_source_checkout,
    verify_hermes_python_preflight,
)
from compat.harness.profile import (
    IsolatedHermesProfile,
    build_clean_env,
    create_hermes_launcher,
    create_isolated_profile,
    reset_hermes_inprocess_state,
)

__all__ = [
    "CompatConfig",
    "DEFAULT_OLLAMA_CONTEXT_LENGTH",
    "DEFAULT_OLLAMA_MODEL",
    "EvidenceRecorder",
    "IsolatedHermesProfile",
    "IsolatedSessionsGateway",
    "LoopbackOllamaServer",
    "OllamaModelInfo",
    "PreflightError",
    "WALTZ_REPO_ROOT",
    "assert_no_profile_gateway_running",
    "build_clean_env",
    "create_hermes_launcher",
    "create_isolated_profile",
    "create_run_root",
    "find_free_loopback_port",
    "find_profile_gateway_pids",
    "reap_profile_gateway",
    "reset_hermes_inprocess_state",
    "resolve_hermes_git_identity",
    "resolve_ollama_bin",
    "validate_hermes_source_checkout",
    "verify_hermes_python_preflight",
]
