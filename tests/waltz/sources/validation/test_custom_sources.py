"""Unit tests for waltz.sources.validation.custom_sources."""

from __future__ import annotations

import pytest

from waltz.sources.validation.custom_sources import validate_custom_sources


def test_validate_custom_sources_normalizes_connector_mcp_and_plugin() -> None:
    result = validate_custom_sources(
        [
            {
                "name": " LinearIssues ",
                "tool": "connectors__linear__LINEAR_LIST_ISSUES",
                "params": {"limit": 10},
                "items_path": " data.nodes ",
            },
            {
                "name": "GitHubPRs",
                "kind": "MCP",
                "server": " github ",
                "tool": "list_pull_requests",
                "params": None,
                "id_field": "  ",
            },
            {
                "name": "LocalFeed",
                "kind": "plugin",
                "tool": "feed_list_entries",
            },
        ]
    )
    assert len(result) == 3

    assert result[0]["name"] == "LinearIssues"
    assert result[0]["kind"] == "connector"
    assert result[0]["items_path"] == "data.nodes"
    assert result[0]["id_field"] == "id"
    assert result[0]["title_field"] == "title"
    assert "server" not in result[0]

    assert result[1]["kind"] == "mcp"
    assert result[1]["server"] == "github"
    assert result[1]["params"] == {}
    assert result[1]["id_field"] == "id"

    assert result[2]["kind"] == "plugin"
    assert result[2]["tool"] == "feed_list_entries"


def test_validate_custom_sources_rejects_invalid_shapes_and_duplicates() -> None:
    with pytest.raises(ValueError, match="must be a list"):
        validate_custom_sources("not-a-list")

    with pytest.raises(ValueError, match="must be a JSON object"):
        validate_custom_sources(["not-a-dict"])

    with pytest.raises(ValueError, match="name"):
        validate_custom_sources([{"name": "   ", "tool": "LINEAR_LIST_ISSUES"}])

    with pytest.raises(ValueError, match="Duplicate custom source name"):
        validate_custom_sources(
            [
                {"name": "Feed", "kind": "plugin", "tool": "feed_list_items"},
                {"name": "feed", "kind": "plugin", "tool": "feed_get_items"},
            ]
        )


def test_validate_custom_sources_rejects_invalid_kind_server_params_and_mapping_types() -> None:
    with pytest.raises(ValueError, match="Invalid 'custom_sources\\[0\\]\\.kind'"):
        validate_custom_sources([{"name": "x", "kind": "webhook", "tool": "list_items"}])

    with pytest.raises(ValueError, match="kind' must be a string"):
        validate_custom_sources([{"name": "x", "kind": 123, "tool": "list_items"}])

    with pytest.raises(ValueError, match="server"):
        validate_custom_sources([{"name": "x", "kind": "mcp", "tool": "list_items"}])

    with pytest.raises(ValueError, match="params"):
        validate_custom_sources(
            [{"name": "x", "kind": "plugin", "tool": "list_items", "params": ["bad"]}]
        )

    with pytest.raises(ValueError, match="id_field"):
        validate_custom_sources(
            [{"name": "x", "kind": "plugin", "tool": "list_items", "id_field": 42}]
        )


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "c", "kind": "connector", "tool": "connectors__gmail__GMAIL_SEND_EMAIL"},
        {"name": "c_prefix", "kind": "connector", "tool": "LINEAR_LIST_ISSUES"},
        {"name": "m", "kind": "mcp", "server": "github", "tool": "delete_issue"},
        {"name": "p", "kind": "plugin", "tool": "waltz_list_routes"},
        {"name": "p2", "kind": "plugin", "tool": "execute_shell"},
    ],
)
def test_validate_custom_sources_enforces_readonly_tool_policy(entry: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        validate_custom_sources([entry])
