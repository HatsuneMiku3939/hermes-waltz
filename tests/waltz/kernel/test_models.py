"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import unittest

from waltz.kernel.models import (
    compute_snapshot_hash,
    format_duration_minutes,
    normalize_remind_before_map,
    parse_duration_minutes,
    parse_remind_before_durations,
)


class TestSnapshotHash(unittest.TestCase):
    def test_deterministic_16_char_lowercase_hex(self) -> None:
        h1 = compute_snapshot_hash({"b": 2, "a": 1, "nested": {"y": True, "x": "ok"}})
        h2 = compute_snapshot_hash({"nested": {"x": "ok", "y": True}, "a": 1, "b": 2})
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h1.lower())
        int(h1, 16)

    def test_distinct_fields_produce_distinct_hashes(self) -> None:
        h1 = compute_snapshot_hash({"id": "evt-1", "updated": "2026-12-14T10:00:00Z"})
        h2 = compute_snapshot_hash({"id": "evt-1", "updated": "2026-12-14T10:05:00Z"})
        self.assertNotEqual(h1, h2)


class TestKernelModels(unittest.TestCase):
    def test_remind_before_duration_parsing_and_formatting(self) -> None:
        self.assertEqual(parse_duration_minutes("1h30m"), 90)
        self.assertEqual(parse_duration_minutes("1h 30m"), 90)
        self.assertEqual(parse_duration_minutes("45m"), 45)
        self.assertEqual(parse_duration_minutes("2d"), 2880)
        self.assertEqual(parse_duration_minutes("2d 4h"), 3120)
        self.assertEqual(parse_duration_minutes("2d   4h   15m"), 3135)
        self.assertEqual(parse_duration_minutes("30"), 30)
        self.assertEqual(parse_duration_minutes(30), 30)
        for bad in (
            "",
            "invalid",
            "-5m",
            "0m",
            "1 2m",
            "1d" + " " * 5000 + "x",
            0,
            True,
            None,
            525_601,
        ):
            with self.assertRaises(ValueError):
                parse_duration_minutes(bad)

        self.assertEqual(parse_remind_before_durations("1h, 30m"), [60, 30])
        self.assertEqual(parse_remind_before_durations("1h 30m"), [90])
        self.assertEqual(parse_remind_before_durations("1h30m"), [90])
        self.assertEqual(parse_remind_before_durations(["1d", "15m"]), [1440, 15])
        self.assertEqual(parse_remind_before_durations(30), [30])
        self.assertEqual(parse_remind_before_durations("30"), [30])
        self.assertEqual(
            parse_remind_before_durations(
                ["1h", "60m", "invalid", "-5m", "0m", "8d", 10081, 0, True, None]
            ),
            [60],
        )
        self.assertEqual(parse_remind_before_durations(None), [])
        self.assertEqual(parse_remind_before_durations(True), [])

        self.assertEqual(format_duration_minutes(90), "1h30m")
        self.assertEqual(format_duration_minutes(60), "1h")
        self.assertEqual(format_duration_minutes(30), "30m")
        self.assertEqual(format_duration_minutes(1440), "1d")

        self.assertEqual(
            normalize_remind_before_map(
                {
                    "evt-1": ["30m", "1h", "bad"],
                    "evt-2": ["invalid"],
                    "  ": ["15m"],
                }
            ),
            {"evt-1": [60, 30]},
        )


if __name__ == "__main__":
    unittest.main()
