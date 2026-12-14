"""Optional zero-credential Open-Meteo weather Inbox source adapter."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def _default_http_get(url: str, timeout_sec: float = 10.0) -> dict[str, Any]:
    """Fetch JSON from an HTTP URL using only the Python standard library."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "hermes-waltz/0.1 (+https://github.com/hermes-waltz)"},
    )
    with urllib.request.urlopen(request, timeout=timeout_sec) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object, got {type(payload).__name__}")
    return payload


def _bucket_probability(percent: float) -> int:
    """Clamp a precipitation probability to [0, 100] and bucket to 10% increments."""
    clamped = max(0, min(100, int(round(percent))))
    return (clamped // 10) * 10


class OpenMeteoWeatherSource:
    """Zero-credential read-only weather source powered by Open-Meteo."""

    def __init__(
        self,
        latitude: float = 0.0,
        longitude: float = 0.0,
        *,
        name: str = "weather",
        label: str | None = None,
        timeout_sec: float = 10.0,
        http_get: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        self.name = name
        self._latitude = float(latitude)
        self._longitude = float(longitude)
        self._label = label
        self._timeout_sec = timeout_sec
        self._http_get = http_get

    def build_url(self) -> str:
        """Build the Open-Meteo forecast query URL for the configured coordinates."""
        params = urllib.parse.urlencode(
            {
                "latitude": f"{self._latitude:.4f}",
                "longitude": f"{self._longitude:.4f}",
                "current": "temperature_2m,precipitation,weather_code",
                "hourly": "precipitation_probability,weather_code",
                "forecast_hours": 6,
                "timezone": "UTC",
            }
        )
        return f"{OPEN_METEO_FORECAST_URL}?{params}"

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll Open-Meteo and emit a single condition-bucketed weather InboxItem."""
        url = self.build_url()
        try:
            if self._http_get is not None:
                payload = self._http_get(url)
            else:
                payload = _default_http_get(url, timeout_sec=self._timeout_sec)
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        if not isinstance(payload, dict):
            return [], f"INVALID_RESPONSE: expected dict, got {type(payload).__name__}"

        current = payload.get("current")
        if not isinstance(current, dict):
            return [], "INVALID_RESPONSE: missing 'current' weather object"

        try:
            temp_raw = current.get("temperature_2m")
            temperature_c = float(temp_raw) if temp_raw is not None else None
            temperature_c_rounded = round(temperature_c) if temperature_c is not None else None

            precip_raw = current.get("precipitation")
            precipitation_mm = float(precip_raw) if precip_raw is not None else 0.0
            is_precipitating = precipitation_mm > 0.0

            code_raw = current.get("weather_code")
            weather_code = int(code_raw) if code_raw is not None else None

            hourly = payload.get("hourly")
            hourly_probs: list[Any] = []
            if isinstance(hourly, dict):
                raw_probs = hourly.get("precipitation_probability")
                if isinstance(raw_probs, list):
                    hourly_probs = raw_probs[:6]

            numeric_probs = [float(p) for p in hourly_probs if p is not None]
            max_precip_prob_6h = max(numeric_probs) if numeric_probs else 0.0
            max_precip_prob_bucket = _bucket_probability(max_precip_prob_6h)
        except (TypeError, ValueError) as exc:
            return [], f"PARSE_ERROR: {exc}"

        item_id = f"{self._latitude:.2f},{self._longitude:.2f}"
        stable_fields = {
            "item_id": item_id,
            "weather_code": weather_code,
            "is_precipitating": is_precipitating,
            "max_precip_prob_bucket": max_precip_prob_bucket,
            "temperature_c_rounded": temperature_c_rounded,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)

        metadata: dict[str, Any] = {
            "latitude": self._latitude,
            "longitude": self._longitude,
            "temperature_c": temperature_c,
            "temperature_c_rounded": temperature_c_rounded,
            "precipitation_mm": precipitation_mm,
            "is_precipitating": is_precipitating,
            "weather_code": weather_code,
            "max_precip_prob_6h": round(max_precip_prob_6h, 1),
            "max_precip_prob_bucket": max_precip_prob_bucket,
        }
        if self._label:
            metadata["label"] = self._label

        return [
            InboxItem(
                source=self.name,
                item_id=item_id,
                kind="weather_forecast",
                snapshot_hash=snapshot_hash,
                metadata=metadata,
            )
        ], None
