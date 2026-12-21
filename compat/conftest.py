"""Pytest fixtures and evidence reporting for the opt-in Hermes compatibility suite."""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    OLLAMA_BACKEND_FAKE,
    CompatConfig,
    EvidenceRecorder,
    FakeOllamaServer,
    LoopbackOllamaServer,
    OllamaModelInfo,
    PreflightError,
)


def _ensure_pinned_sys_path(config: CompatConfig) -> None:
    """Ensure pinned upstream Hermes checkout and Waltz repo lead sys.path."""
    for entry in (str(config.waltz_repo), str(config.hermes_src)):
        while entry in sys.path:
            sys.path.remove(entry)
    sys.path.insert(0, str(config.hermes_src))
    sys.path.insert(1, str(config.waltz_repo))


def _get_or_create_recorder(pytest_config: pytest.Config) -> EvidenceRecorder:
    recorder = getattr(pytest_config, "_waltz_evidence_recorder", None)
    if isinstance(recorder, EvidenceRecorder):
        return recorder
    recorder = EvidenceRecorder(
        hermes_src=os.environ.get("WALTZ_COMPAT_HERMES_SRC", ""),
        hermes_python=os.environ.get("WALTZ_COMPAT_HERMES_PYTHON", ""),
        hermes_commit="",
        hermes_tag=os.environ.get("WALTZ_COMPAT_HERMES_TAG", ""),
        ollama_backend=os.environ.get("WALTZ_COMPAT_OLLAMA_BACKEND", OLLAMA_BACKEND_FAKE),
    )
    pytest_config._waltz_evidence_recorder = recorder  # type: ignore[attr-defined]
    return recorder


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "ollama: exercises Light and Full triage against fake (default) or real loopback Ollama",
    )
    config.addinivalue_line("markers", "webapp: separate Webapp API and sidebar discovery gate")
    _get_or_create_recorder(config)


@pytest.fixture(scope="session")
def compat_config(request: pytest.FixtureRequest) -> CompatConfig:
    recorder = _get_or_create_recorder(request.config)
    try:
        cfg = CompatConfig.from_env()
    except PreflightError as exc:
        recorder.preflight_error = str(exc)
        pytest.fail(f"[PREFLIGHT_ERROR] {exc}", pytrace=False)
    _ensure_pinned_sys_path(cfg)
    recorder.hermes_src = str(cfg.hermes_src)
    recorder.hermes_python = str(cfg.hermes_python)
    recorder.hermes_commit = cfg.hermes_commit
    recorder.hermes_tag = cfg.hermes_tag
    recorder.ollama_backend = cfg.ollama_backend
    return cfg


@pytest.fixture(scope="session")
def compat_workdir(
    request: pytest.FixtureRequest,
    compat_config: CompatConfig,
) -> Iterator[Path]:
    if compat_config.workdir is not None:
        compat_config.workdir.mkdir(parents=True, exist_ok=True)
        request.config._waltz_compat_workdir = compat_config.workdir  # type: ignore[attr-defined]
        yield compat_config.workdir
        return
    with tempfile.TemporaryDirectory(prefix="waltz-compat-") as tmp:
        path = Path(tmp)
        request.config._waltz_compat_workdir = path  # type: ignore[attr-defined]
        yield path


@pytest.fixture(scope="session")
def evidence_recorder(
    request: pytest.FixtureRequest,
    compat_config: CompatConfig,
    compat_workdir: Path,
) -> Iterator[EvidenceRecorder]:
    recorder = _get_or_create_recorder(request.config)
    recorder.hermes_src = str(compat_config.hermes_src)
    recorder.hermes_python = str(compat_config.hermes_python)
    recorder.hermes_commit = compat_config.hermes_commit
    recorder.hermes_tag = compat_config.hermes_tag
    recorder.ollama_backend = compat_config.ollama_backend
    yield recorder


@pytest.fixture(scope="session")
def ollama_server(
    compat_config: CompatConfig,
    compat_workdir: Path,
    evidence_recorder: EvidenceRecorder,
) -> Iterator[tuple[LoopbackOllamaServer | FakeOllamaServer, OllamaModelInfo]]:
    if compat_config.ollama_backend == OLLAMA_BACKEND_FAKE:
        fake_server = FakeOllamaServer(
            model_name=compat_config.ollama_model,
            context_length=compat_config.ollama_context_length,
        )
        fake_server.start()
        fake_info = fake_server.model_info()
        evidence_recorder.ollama_model = {
            "backend": OLLAMA_BACKEND_FAKE,
            "real_inference": False,
            "scenario_coverage": "deterministic_fake_ollama",
            "name": fake_info.name,
            "loopback_url": fake_server.openai_base_url,
            "context_length": compat_config.ollama_context_length,
            "note": (
                "Deterministic fake loopback Ollama endpoint (scenario coverage only; "
                "does not measure real model inference or performance)."
            ),
        }
        try:
            yield fake_server, fake_info
        finally:
            fake_server.stop()
            fake_server.assert_stopped()
        return

    models_dir = compat_config.ollama_models_dir or (compat_workdir / "ollama-models")
    log_path = compat_workdir / "ollama-serve.log"
    server = LoopbackOllamaServer(
        models_dir=models_dir,
        log_path=log_path,
        ollama_bin=compat_config.ollama_bin,
        context_length=compat_config.ollama_context_length,
        kv_cache_type=compat_config.ollama_kv_cache_type,
        ready_timeout_sec=compat_config.ollama_ready_timeout_sec,
    )
    try:
        server.start()
        model_info = server.ensure_model(
            compat_config.ollama_model,
            skip_pull=compat_config.ollama_skip_pull,
            pull_timeout_sec=compat_config.ollama_pull_timeout_sec,
        )
    except PreflightError as exc:
        server.stop()
        evidence_recorder.preflight_error = str(exc)
        pytest.fail(f"[PREFLIGHT_ERROR] {exc}", pytrace=False)

    evidence_recorder.ollama_model = {
        "backend": "real",
        "real_inference": True,
        **model_info.to_dict(),
        "loopback_url": server.openai_base_url,
        "server_start_sec": round(server.start_duration_sec, 3),
        "context_length": compat_config.ollama_context_length,
        "kv_cache_type": compat_config.ollama_kv_cache_type or "default",
    }
    try:
        yield server, model_info
    finally:
        server.stop()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[Any]
) -> Generator[None, Any, None]:
    outcome = yield
    rep = outcome.get_result()
    recorder = _get_or_create_recorder(item.config)

    failure_kind = ""
    error_summary = ""
    if rep.failed:
        longrepr = str(rep.longrepr)
        if "[PREFLIGHT_ERROR]" in longrepr:
            failure_kind = "preflight"
        elif rep.when == "setup":
            failure_kind = "setup_error"
        elif rep.when == "teardown":
            failure_kind = "teardown_error"
        else:
            failure_kind = "compatibility"
        error_summary = longrepr.splitlines()[-1] if longrepr else ""
    elif rep.skipped:
        error_summary = (
            str(rep.longrepr[-1]) if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
        )

    recorder.record_phase(
        item.nodeid,
        rep.when,
        rep.outcome,
        duration_sec=getattr(rep, "duration", None),
        failure_kind=failure_kind,
        error_summary=error_summary,
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    recorder = getattr(session.config, "_waltz_evidence_recorder", None)
    if not isinstance(recorder, EvidenceRecorder):
        return
    report_path_raw = os.environ.get("WALTZ_COMPAT_REPORT_JSON", "").strip()
    workdir = getattr(session.config, "_waltz_compat_workdir", None)
    if report_path_raw:
        report_path = Path(report_path_raw)
    elif isinstance(workdir, Path) and workdir.exists():
        report_path = workdir / "compat-report.json"
    else:
        return
    recorder.write(report_path)
