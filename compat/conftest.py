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
    CompatConfig,
    EvidenceRecorder,
    FakeOllamaServer,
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
    )
    pytest_config._waltz_evidence_recorder = recorder  # type: ignore[attr-defined]
    return recorder


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "ollama: exercises Light and Full triage against the deterministic loopback Fake LLM server",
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
    yield recorder


@pytest.fixture(scope="session")
def ollama_server(
    compat_config: CompatConfig,
    evidence_recorder: EvidenceRecorder,
) -> Iterator[tuple[FakeOllamaServer, OllamaModelInfo]]:
    fake_server = FakeOllamaServer(
        model_name=compat_config.ollama_model,
        context_length=compat_config.ollama_context_length,
    )
    fake_server.start()
    fake_info = fake_server.model_info()
    evidence_recorder.ollama_model = {
        "real_inference": False,
        "scenario_coverage": "deterministic_fake_ollama",
        "name": fake_info.name,
        "loopback_url": fake_server.openai_base_url,
        "context_length": compat_config.ollama_context_length,
        "note": (
            "Deterministic fake loopback OpenAI/Ollama endpoint (protocol and scenario coverage; "
            "does not measure real model inference or performance)."
        ),
    }
    try:
        yield fake_server, fake_info
    finally:
        fake_server.stop()
        fake_server.assert_stopped()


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
