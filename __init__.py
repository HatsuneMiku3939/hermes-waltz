"""Hermes Waltz standalone plugin entrypoint."""

import sys
from pathlib import Path

_PLUGIN_ROOT = str(Path(__file__).resolve().parent)
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from waltz.hermes_adapter.plugin import register  # noqa: E402

__all__ = ["register"]
