"""Loopback Ollama server lifecycle and model discovery."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from compat.harness.config import (
    DEFAULT_OLLAMA_CONTEXT_LENGTH,
    PreflightError,
    find_free_loopback_port,
)


def resolve_ollama_bin(configured: str = "ollama") -> str:
    """Resolve the ollama binary path without relying on live Hermes directories."""
    if os.path.isabs(configured) and os.access(configured, os.X_OK):
        return configured
    found = shutil.which(configured)
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / configured
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise PreflightError(f"Ollama CLI binary not found: {configured!r}")


@dataclass
class OllamaModelInfo:
    """Identity and metadata reported by the local loopback Ollama server."""

    name: str
    digest: str = ""
    size_bytes: int = 0
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    pulled: bool = False
    pull_duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "digest": self.digest,
            "size_bytes": self.size_bytes,
            "parameter_size": self.parameter_size,
            "quantization_level": self.quantization_level,
            "family": self.family,
            "pulled": self.pulled,
            "pull_duration_sec": round(self.pull_duration_sec, 3),
        }


class LoopbackOllamaServer:
    """Manages an isolated, loopback-only ``ollama serve`` child process.

    Starts on a free ``127.0.0.1:<port>`` with ``OLLAMA_NO_CLOUD=1``,
    ``OLLAMA_NUM_PARALLEL=1``, ``OLLAMA_CONTEXT_LENGTH=65536`` (configurable),
    and terminates ONLY the child process it spawned on exit or failure.
    """

    def __init__(
        self,
        *,
        models_dir: Path,
        log_path: Path,
        ollama_bin: str = "ollama",
        context_length: int = DEFAULT_OLLAMA_CONTEXT_LENGTH,
        kv_cache_type: str = "",
        ready_timeout_sec: float = 30.0,
    ) -> None:
        self.models_dir = models_dir
        self.log_path = log_path
        self.ollama_bin = resolve_ollama_bin(ollama_bin)
        self.context_length = context_length
        self.kv_cache_type = kv_cache_type
        self.ready_timeout_sec = ready_timeout_sec
        self.port: int = 0
        self.host: str = ""
        self.base_url: str = ""
        self.openai_base_url: str = ""
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_handle: Any = None
        self.start_duration_sec: float = 0.0

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.port = find_free_loopback_port()
        self.host = f"127.0.0.1:{self.port}"
        self.base_url = f"http://{self.host}"
        self.openai_base_url = f"{self.base_url}/v1"

        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(self.models_dir.parent / "ollama-home"),
            "OLLAMA_HOST": self.host,
            "OLLAMA_MODELS": str(self.models_dir),
            "OLLAMA_NO_CLOUD": "1",
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_CONTEXT_LENGTH": str(self.context_length),
            "OLLAMA_MAX_LOADED_MODELS": "1",
        }
        Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
        if self.kv_cache_type:
            env["OLLAMA_FLASH_ATTENTION"] = "1"
            env["OLLAMA_KV_CACHE_TYPE"] = self.kv_cache_type

        t0 = time.monotonic()
        self._log_handle = self.log_path.open("wb")
        self._proc = subprocess.Popen(
            [self.ollama_bin, "serve"],
            env=env,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            self._wait_ready()
        except Exception:
            self.stop()
            raise
        self.start_duration_sec = time.monotonic() - t0

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.ready_timeout_sec
        last_err = ""
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise PreflightError(
                    f"Loopback ollama serve exited early (code={self._proc.returncode}). "
                    f"Log: {self._tail_log()}"
                )
            try:
                with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=2.0) as resp:
                    if resp.status == 200:
                        return
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.2)
        raise PreflightError(
            f"Loopback ollama serve did not become ready within {self.ready_timeout_sec}s "
            f"at {self.base_url}: {last_err}. Log: {self._tail_log()}"
        )

    def _tail_log(self, max_chars: int = 1000) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            return text[-max_chars:]
        except OSError:
            return ""

    def list_models(self) -> list[dict[str, Any]]:
        with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=10.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = payload.get("models")
        return list(models) if isinstance(models, list) else []

    def ensure_model(
        self,
        model_name: str,
        *,
        skip_pull: bool = False,
        pull_timeout_sec: float = 300.0,
    ) -> OllamaModelInfo:
        """Verify model exists locally (or pull from official Ollama registry) and return digest."""
        entry = self._find_model_entry(model_name)
        pulled = False
        pull_dur = 0.0
        if entry is None:
            if skip_pull:
                raise PreflightError(
                    f"Ollama model {model_name!r} not found in {self.models_dir} and "
                    "--skip-pull was set."
                )
            t0 = time.monotonic()
            pull_env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(self.models_dir.parent / "ollama-home"),
                "OLLAMA_HOST": self.host,
                "OLLAMA_MODELS": str(self.models_dir),
                "OLLAMA_NO_CLOUD": "1",
            }
            try:
                proc = subprocess.run(
                    [self.ollama_bin, "pull", model_name],
                    env=pull_env,
                    capture_output=True,
                    text=True,
                    timeout=pull_timeout_sec,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise PreflightError(
                    f"Timed out pulling Ollama model {model_name!r} after {pull_timeout_sec}s"
                ) from exc
            pull_dur = time.monotonic() - t0
            if proc.returncode != 0:
                raise PreflightError(
                    f"Failed to pull Ollama model {model_name!r} (exit={proc.returncode}): "
                    f"{(proc.stderr or proc.stdout).strip()[-400:]}"
                )
            pulled = True
            entry = self._find_model_entry(model_name)
            if entry is None:
                raise PreflightError(
                    f"Ollama pull succeeded for {model_name!r}, but model not listed in /api/tags"
                )

        raw_details = entry.get("details")
        details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
        return OllamaModelInfo(
            name=str(entry.get("name") or model_name),
            digest=str(entry.get("digest") or ""),
            size_bytes=int(entry.get("size") or 0),
            parameter_size=str(details.get("parameter_size") or ""),
            quantization_level=str(details.get("quantization_level") or ""),
            family=str(details.get("family") or ""),
            pulled=pulled,
            pull_duration_sec=pull_dur,
        )

    def _find_model_entry(self, model_name: str) -> dict[str, Any] | None:
        wanted = model_name.strip()
        wanted_alt = f"{wanted}:latest" if ":" not in wanted else wanted
        for item in self.list_models():
            name = str(item.get("name") or "")
            if name in {wanted, wanted_alt}:
                return item
        return None

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=8.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    proc.kill()
                proc.wait(timeout=5.0)
        if self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None

    def __enter__(self) -> LoopbackOllamaServer:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()
