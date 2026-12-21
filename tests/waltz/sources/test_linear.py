"""Offline unit tests for waltz.sources.linear."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.sources.connector_port import READONLY_CONNECTOR_ALLOWLIST
from waltz.sources.linear import (
    LINEAR_GET_CURRENT_USER_TOOL,
    LINEAR_GET_ISSUE_TOOL,
    LINEAR_LIST_ISSUES_TOOL,
    MAX_SNIPPET_LENGTH,
    LinearSource,
)


class TestLinearSource(unittest.TestCase):
    def test_tools_are_in_readonly_allowlist(self) -> None:
        self.assertIn(LINEAR_LIST_ISSUES_TOOL, READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(LINEAR_GET_ISSUE_TOOL, READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(LINEAR_GET_CURRENT_USER_TOOL, READONLY_CONNECTOR_ALLOWLIST)

    def test_poll_resolves_me_once_normalizes_and_excludes_completed(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        long_desc = "D" * (MAX_SNIPPET_LENGTH + 30)
        issues_resp = {
            "response": {
                "successful": True,
                "data": {
                    "issues": [
                        {
                            "id": "iss-1",
                            "identifier": "ENG-101",
                            "title": "Fix race condition",
                            "description": long_desc,
                            "priority": 2,
                            "updatedAt": "2026-12-20T08:30:00Z",
                            "dueDate": "2026-12-22",
                            "url": "https://linear.app/team/issue/ENG-101",
                            "state": {"name": "In Progress", "type": "started"},
                            "assignee": {"id": "user-me", "name": "Alex"},
                            "project": {"id": "proj-1", "name": "Core"},
                        },
                        {
                            "id": "iss-done",
                            "identifier": "ENG-102",
                            "title": "Already done",
                            "state": {"name": "Done", "type": "completed"},
                        },
                        {
                            "id": "iss-cancel",
                            "identifier": "ENG-103",
                            "title": "Canceled",
                            "state": {"name": "Canceled", "type": "canceled"},
                        },
                    ],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                },
            }
        }
        conn = StubConnector(
            responses=[
                {"response": {"successful": True, "data": {"user": {"id": "user-me"}}}},
                issues_resp,
                issues_resp,
            ]
        )
        src = LinearSource(connector=conn, clock=clock, assignee_id="me", project_id="proj-1")
        items1, err1 = src.poll()
        items2, err2 = src.poll()

        self.assertIsNone(err1)
        self.assertIsNone(err2)
        self.assertFalse(src.last_poll_truncated)
        # GET_CURRENT_USER called only once across two polls
        self.assertEqual(len(conn.calls), 3)
        self.assertEqual(conn.calls[0][0], LINEAR_GET_CURRENT_USER_TOOL)
        self.assertEqual(conn.calls[1][0], LINEAR_LIST_ISSUES_TOOL)
        self.assertEqual(conn.calls[1][1]["assignee_id"], "user-me")
        self.assertEqual(conn.calls[1][1]["project_id"], "proj-1")
        self.assertEqual(conn.calls[1][1]["include_transitions"], False)

        self.assertEqual(len(items1), 1)
        item = items1[0]
        self.assertEqual(item.item_id, "iss-1")
        self.assertEqual(item.kind, "linear_issue")
        self.assertEqual(item.metadata["identifier"], "ENG-101")
        self.assertEqual(item.metadata["state"], "In Progress")
        self.assertEqual(item.metadata["state_type"], "started")
        self.assertEqual(item.metadata["due_at"], "2026-12-22")
        self.assertEqual(item.metadata["timestamp"], "2026-12-20T08:30:00Z")
        self.assertEqual(len(item.metadata["snippet"]), MAX_SNIPPET_LENGTH)
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)

    def test_poll_fails_closed_when_me_resolution_fails(self) -> None:
        conn = StubConnector({"error": {"code": "AUTH_ERROR", "message": "expired"}})
        src = LinearSource(connector=conn, assignee_id="me")
        items, err = src.poll()
        self.assertEqual(items, [])
        self.assertIn("AUTH_ERROR", err or "")
        self.assertEqual(len(conn.calls), 1)
        self.assertEqual(conn.calls[0][0], LINEAR_GET_CURRENT_USER_TOOL)

    def test_poll_paginates_with_cycle_guard_and_partial_page_truncation(self) -> None:
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": {
                                "nodes": [
                                    {
                                        "id": "i1",
                                        "title": "One",
                                        "state": {"name": "Todo", "type": "unstarted"},
                                    }
                                ],
                                "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                            }
                        }
                    }
                },
                {
                    "response": {
                        "data": {
                            "issues": {
                                "nodes": [
                                    {
                                        "id": "i2",
                                        "title": "Two",
                                        "state": {"name": "Todo", "type": "unstarted"},
                                    }
                                ],
                                "pageInfo": {"hasNextPage": True, "endCursor": "c2"},
                            }
                        }
                    }
                },
            ]
        )
        src = LinearSource(connector=conn, assignee_id="", max_pages=2)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["i1", "i2"])
        self.assertTrue(src.last_poll_truncated)
        self.assertNotIn("assignee_id", conn.calls[0][1])
        self.assertEqual(conn.calls[1][1]["after"], "c1")

        # Partial failure on page 2 keeps page 1 items and marks truncated
        partial_conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": [{"id": "i1", "title": "One"}],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                },
                RuntimeError("503 upstream"),
            ]
        )
        partial_src = LinearSource(connector=partial_conn, assignee_id="user-explicit")
        p_items, p_err = partial_src.poll()
        self.assertEqual([i.item_id for i in p_items], ["i1"])
        self.assertIn("503 upstream", p_err or "")
        self.assertTrue(partial_src.last_poll_truncated)

    def test_poll_handles_empty_relay_nodes_and_repeated_cursor_cycle(self) -> None:
        empty_conn = StubConnector(
            {
                "response": {
                    "data": {
                        "issues": {
                            "nodes": [],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    }
                }
            }
        )
        empty_src = LinearSource(connector=empty_conn, assignee_id="")
        items, err = empty_src.poll()
        self.assertIsNone(err)
        self.assertEqual(items, [])
        self.assertFalse(empty_src.last_poll_truncated)

        cycle_conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": {
                                "nodes": [{"id": "i1", "title": "One"}],
                                "pageInfo": {"hasNextPage": True, "endCursor": "same-cursor"},
                            }
                        }
                    }
                },
                {
                    "response": {
                        "data": {
                            "issues": {
                                "nodes": [{"id": "i2", "title": "Two"}],
                                "pageInfo": {"hasNextPage": True, "endCursor": "same-cursor"},
                            }
                        }
                    }
                },
            ]
        )
        cycle_src = LinearSource(connector=cycle_conn, assignee_id="", max_pages=5)
        c_items, c_err = cycle_src.poll()
        self.assertIsNone(c_err)
        self.assertEqual([i.item_id for i in c_items], ["i1", "i2"])
        self.assertFalse(cycle_src.last_poll_truncated)
        self.assertEqual(len(cycle_conn.calls), 2)

    def test_refetch_items_handles_completed_archived_null_404_and_transient(self) -> None:
        conn = StubConnector(
            responses=[
                # Completed issue bypasses exclude_completed during refetch
                {
                    "response": {
                        "data": {
                            "issue": {
                                "id": "i-done",
                                "identifier": "ENG-1",
                                "title": "Finished",
                                "state": {"name": "Done", "type": "completed"},
                                "updatedAt": "2026-12-20T10:00:00Z",
                            }
                        }
                    }
                },
                # Archived issue
                {
                    "response": {
                        "data": {
                            "issue": {
                                "id": "i-arch",
                                "identifier": "ENG-2",
                                "title": "Old",
                                "archivedAt": "2026-12-20T10:05:00Z",
                            }
                        }
                    }
                },
                # Null issue -> deleted_ids
                {"response": {"data": {"issue": None}}},
                # 404 -> deleted_ids
                {"error": {"code": 404, "message": "Not Found"}},
                # Transient error -> failed_ids
                RuntimeError("429 rate limited"),
            ]
        )
        src = LinearSource(connector=conn, exclude_completed=True)
        res = src.refetch_items(["i-done", "i-arch", "i-null", "i-404", "i-429"])

        self.assertEqual([i.item_id for i in res.items], ["i-done", "i-arch"])
        self.assertEqual(res.items[0].metadata["state_type"], "completed")
        self.assertEqual(res.items[1].metadata["status"], "archived")
        self.assertEqual(res.deleted_ids, ["i-null", "i-404"])
        self.assertEqual(res.failed_ids, ["i-429"])
        self.assertIn("429", res.error or "")

    def test_poll_page0_errors_return_empty_and_reset_truncated(self) -> None:
        cases: list[tuple[str, dict[str, Any] | Exception, str]] = [
            ("exception", RuntimeError("boom"), "RuntimeError: boom"),
            (
                "error_dict",
                {"error": {"code": "UPSTREAM_502", "message": "bad gateway"}},
                "UPSTREAM_502: bad gateway",
            ),
            (
                "missing_issues",
                {"response": {"data": {"unexpected": True}}},
                "INVALID_RESPONSE: issues list is missing",
            ),
        ]
        for label, failure, expected_err in cases:
            with self.subTest(case=label):
                conn = StubConnector(
                    responses=[
                        # First poll truncates at max_pages=1
                        {
                            "response": {
                                "data": {
                                    "issues": [{"id": "i1", "title": "One"}],
                                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                                }
                            }
                        },
                        # Second poll fails on page 0
                        failure,
                    ]
                )
                src = LinearSource(connector=conn, assignee_id="", max_pages=1)
                first_items, first_err = src.poll()
                self.assertIsNone(first_err)
                self.assertEqual([i.item_id for i in first_items], ["i1"])
                self.assertTrue(src.last_poll_truncated)

                items, err = src.poll()
                self.assertEqual(items, [])
                self.assertEqual(err, expected_err)
                self.assertFalse(src.last_poll_truncated)

    def test_poll_page2_error_dict_missing_issues_and_zero_kept_items(self) -> None:
        page0_with_item = {
            "response": {
                "data": {
                    "issues": [{"id": "i1", "title": "One"}],
                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                }
            }
        }
        cases: list[tuple[str, dict[str, Any] | Exception, str]] = [
            (
                "error_dict",
                {"error": {"code": "RATE_LIMIT", "message": "slow down"}},
                "RATE_LIMIT: slow down",
            ),
            (
                "missing_issues",
                {"response": {"data": {"issues": "not-a-list"}}},
                "INVALID_RESPONSE: issues list is missing",
            ),
        ]
        for label, page2_failure, expected_err in cases:
            with self.subTest(case=label):
                conn = StubConnector(responses=[page0_with_item, page2_failure])
                src = LinearSource(connector=conn, assignee_id="", max_pages=3)
                items, err = src.poll()
                self.assertEqual([i.item_id for i in items], ["i1"])
                self.assertEqual(err, expected_err)
                self.assertTrue(src.last_poll_truncated)

        # Page 0 yields 0 kept items (all filtered as completed/canceled), page 2 fails
        filtered_conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": [
                                {
                                    "id": "done-1",
                                    "title": "Done",
                                    "state": {"name": "Done", "type": "completed"},
                                },
                                {
                                    "id": "cancel-1",
                                    "title": "Canceled",
                                    "state": {"name": "Canceled", "type": "canceled"},
                                },
                            ],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                },
                {"error": {"code": "TEMP_FAIL", "message": "try again"}},
            ]
        )
        filtered_src = LinearSource(connector=filtered_conn, assignee_id="", max_pages=3)
        f_items, f_err = filtered_src.poll()
        self.assertEqual(f_items, [])
        self.assertEqual(f_err, "TEMP_FAIL: try again")
        self.assertTrue(filtered_src.last_poll_truncated)

    def test_poll_effective_cap_boundaries_and_cross_page_dedup(self) -> None:
        # Exceeding effective_cap mid-page sets truncated=True without fetching next page
        mid_conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": [
                                {"id": "i1", "title": "One"},
                                {"id": "i2", "title": "Two"},
                                {"id": "i3", "title": "Three"},
                            ],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                }
            ]
        )
        mid_src = LinearSource(
            connector=mid_conn, assignee_id="", max_results=2, max_total_items=2, max_pages=3
        )
        items, err = mid_src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["i1", "i2"])
        self.assertTrue(mid_src.last_poll_truncated)
        self.assertEqual(len(mid_conn.calls), 1)

        # Hitting effective_cap at page end with hasNextPage=True and unseen cursor -> truncated=True
        end_trunc_conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": [
                                {"id": "i1", "title": "One"},
                                {"id": "i2", "title": "Two"},
                            ],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                }
            ]
        )
        end_trunc_src = LinearSource(
            connector=end_trunc_conn,
            assignee_id="",
            max_results=2,
            max_total_items=2,
            max_pages=3,
        )
        et_items, et_err = end_trunc_src.poll()
        self.assertIsNone(et_err)
        self.assertEqual([i.item_id for i in et_items], ["i1", "i2"])
        self.assertTrue(end_trunc_src.last_poll_truncated)
        self.assertEqual(len(end_trunc_conn.calls), 1)

        # Hitting effective_cap at page end with hasNextPage=False or empty/repeated cursor -> False
        for label, page2_info in [
            ("has_next_false", {"hasNextPage": False, "endCursor": "c2"}),
            ("empty_cursor", {"hasNextPage": True, "endCursor": ""}),
            ("repeated_cursor", {"hasNextPage": True, "endCursor": "c1"}),
        ]:
            with self.subTest(end_case=label):
                conn = StubConnector(
                    responses=[
                        {
                            "response": {
                                "data": {
                                    "issues": [{"id": "i1", "title": "One"}],
                                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                                }
                            }
                        },
                        {
                            "response": {
                                "data": {
                                    "issues": [
                                        # Duplicate across pages is skipped without counting toward cap
                                        {"id": "i1", "title": "One dup"},
                                        {"id": "i2", "title": "Two"},
                                    ],
                                    "pageInfo": page2_info,
                                }
                            }
                        },
                    ]
                )
                src = LinearSource(
                    connector=conn, assignee_id="", max_results=2, max_total_items=2, max_pages=4
                )
                c_items, c_err = src.poll()
                self.assertIsNone(c_err)
                self.assertEqual([i.item_id for i in c_items], ["i1", "i2"])
                self.assertFalse(src.last_poll_truncated)
                self.assertEqual(len(conn.calls), 2)

    def test_poll_formats_call_ids_across_pages(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        now_ts = int(clock.now_utc().astimezone(UTC).timestamp())
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "issues": [{"id": "i1", "title": "One"}],
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                        }
                    }
                },
                {
                    "response": {
                        "data": {
                            "issues": [{"id": "i2", "title": "Two"}],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    }
                },
            ]
        )
        src = LinearSource(connector=conn, clock=clock, assignee_id="", name="linear_team")
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["i1", "i2"])
        self.assertEqual(conn.calls[0][2], f"linear_team-list-issues-{now_ts}")
        self.assertEqual(conn.calls[1][2], f"linear_team-list-issues-{now_ts}-p2")


if __name__ == "__main__":
    unittest.main()
