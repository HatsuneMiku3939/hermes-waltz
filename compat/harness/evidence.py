"""Structured JSON evidence recorder for compatibility runs."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class EvidenceRecorder:
    """Collects structured per-test pytest outcomes separately from supplemental evidence."""

    hermes_src: str
    hermes_python: str
    hermes_commit: str
    hermes_tag: str
    ollama_backend: str = ""
    ollama_model: dict[str, Any] = field(default_factory=dict)
    preflight_error: str = ""
    tests: dict[str, dict[str, Any]] = field(default_factory=dict)
    supplemental_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: dict[str, Any] = field(default_factory=dict)

    def record(self, name: str, data: dict[str, Any]) -> None:
        """Record supplemental per-scenario telemetry without polluting pytest test counts."""
        self.supplemental_evidence[name] = data

    def record_phase(
        self,
        nodeid: str,
        when: str,
        outcome: str,
        *,
        duration_sec: float | None = None,
        failure_kind: str = "",
        error_summary: str = "",
    ) -> None:
        """Record a pytest ``setup``, ``call``, or ``teardown`` report for ``nodeid``."""
        entry = self.tests.setdefault(nodeid, {"phases": {}})
        phases: dict[str, dict[str, Any]] = entry.setdefault("phases", {})
        phase_data: dict[str, Any] = {"outcome": outcome}
        if duration_sec is not None:
            phase_data["duration_sec"] = round(float(duration_sec), 3)
        if failure_kind:
            phase_data["failure_kind"] = failure_kind
        if error_summary:
            phase_data["error_summary"] = error_summary
        phases[when] = phase_data

        # Compute authoritative overall test outcome across all observed phases.
        setup_out = phases.get("setup", {}).get("outcome")
        call_out = phases.get("call", {}).get("outcome")
        teardown_out = phases.get("teardown", {}).get("outcome")

        if setup_out == "failed" or teardown_out == "failed":
            entry["outcome"] = "error"
        elif call_out == "failed":
            entry["outcome"] = "failed"
        elif setup_out == "skipped" or call_out == "skipped":
            entry["outcome"] = "skipped"
        elif call_out == "passed" or (setup_out == "passed" and "outcome" not in entry):
            entry["outcome"] = "passed"

        if failure_kind and (outcome == "failed" or "failure_kind" not in entry):
            entry["failure_kind"] = failure_kind
        if error_summary and (outcome == "failed" or "error_summary" not in entry):
            entry["error_summary"] = error_summary

        phase_durations = [
            float(p["duration_sec"])
            for p in phases.values()
            if isinstance(p.get("duration_sec"), (int, float))
        ]
        if phase_durations:
            entry["duration_sec"] = round(sum(phase_durations), 3)

    def summary(self) -> dict[str, int]:
        counts = {"total": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0}
        for entry in self.tests.values():
            counts["total"] += 1
            out = str(entry.get("outcome") or "")
            if out in counts:
                counts[out] += 1
        return counts

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "hermes_src": self.hermes_src,
            "hermes_python": self.hermes_python,
            "hermes_commit": self.hermes_commit,
            "hermes_tag": self.hermes_tag,
            "ollama_backend": self.ollama_backend,
            "ollama_model": self.ollama_model,
            "preflight_error": self.preflight_error,
            "summary": self.summary(),
            "tests": self.tests,
            "supplemental_evidence": self.supplemental_evidence,
            "notes": self.notes,
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
