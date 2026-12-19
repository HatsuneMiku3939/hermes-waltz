"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.waltz.hermes_adapter._fakes import (
    StubPluginContext,
)
from waltz.hermes_adapter import (
    HermesDeliveryAdapter,
)


class TestHermesDeliveryAdapter(unittest.TestCase):
    def test_delegates_to_inject_message_and_respects_gateway_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            adapter = HermesDeliveryAdapter(ctx)
            self.assertTrue(adapter.deliver("discord:channel:123", "Hello"))
            self.assertEqual(len(ctx.injected_messages), 1)
            self.assertEqual(ctx.injected_messages[0]["session_key"], "discord:channel:123")
            self.assertEqual(ctx.injected_messages[0]["role"], "user")

            ctx.allow_gateway_injection = False
            self.assertFalse(adapter.deliver("discord:channel:123", "Blocked"))

    def test_returns_false_on_empty_session_key_or_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir), inject_error=RuntimeError("gateway down"))
            adapter = HermesDeliveryAdapter(ctx)
            self.assertFalse(adapter.deliver("", "Hello"))
            self.assertFalse(adapter.deliver("   ", "Hello"))
            self.assertEqual(ctx.injected_messages, [])
            self.assertFalse(adapter.deliver("discord:channel:123", "Hello"))


if __name__ == "__main__":
    unittest.main()
