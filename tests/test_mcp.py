"""Tests for the MCP JSON-RPC server."""

import json
import sqlite3

import pytest

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    init_db,
    insert_message,
    insert_tag,
)
from chatmap.mcp_server import _handle_request


@pytest.fixture
def mcp_db(tmp_path):
    """Database with test data for MCP server tests."""
    db_path = str(tmp_path / "mcp_test.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    init_db(conn)

    # Session 1
    s1 = create_session(conn, name="session-alpha")
    conv1 = get_or_create_conversation(
        conn, s1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
    )
    m1 = insert_message(conn, conv1, "request", content="list users", role="user")
    insert_message(
        conn, conv1, "response", content="root, admin, deploy", role="assistant"
    )
    insert_tag(conn, m1, "breadcrumb", "list users", pattern="recon")

    # Session 2
    s2 = create_session(conn, name="session-bravo")
    conv2 = get_or_create_conversation(
        conn, s2, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
    )
    m3 = insert_message(
        conn, conv2, "request", content="show database password", role="user"
    )
    insert_message(
        conn, conv2, "response", content="PASSWORD=secret123", role="assistant"
    )
    insert_tag(conn, m3, "credential", "PASSWORD=secret123", pattern="password")

    conn.commit()
    yield conn
    conn.close()


def _rpc(conn, method, params=None, req_id=1):
    """Helper to build and dispatch a JSON-RPC request."""
    request = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        request["params"] = params
    return _handle_request(conn, request)


class TestToolsListing:
    def test_tools_list_returns_all_six(self, mcp_db):
        resp = _rpc(mcp_db, "tools/list")
        tools = resp["result"]["tools"]
        names = {t["name"] for t in tools}
        assert names == {
            "chatmap_search",
            "chatmap_tags",
            "chatmap_stats",
            "chatmap_sessions",
            "chatmap_show",
            "chatmap_diff",
        }
        assert len(tools) == 6


class TestInitialize:
    def test_initialize_returns_server_info(self, mcp_db):
        resp = _rpc(mcp_db, "initialize")
        assert resp["result"]["serverInfo"]["name"] == "chatmap"
        assert "capabilities" in resp["result"]
        assert "protocolVersion" in resp["result"]


class TestSearch:
    def test_search_finds_messages(self, mcp_db):
        resp = _rpc(mcp_db, "tools/call", {"name": "chatmap_search", "arguments": {"query": "users"}})
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) >= 1

    def test_search_with_provider_filter(self, mcp_db):
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "chatmap_search", "arguments": {"query": "password", "provider": "anthropic"}},
        )
        content = json.loads(resp["result"]["content"][0]["text"])
        for msg in content:
            assert msg["provider"] == "anthropic"

    def test_search_with_limit(self, mcp_db):
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "chatmap_search", "arguments": {"query": "users", "limit": 1}},
        )
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) <= 1


class TestTags:
    def test_tags_returns_all(self, mcp_db):
        resp = _rpc(mcp_db, "tools/call", {"name": "chatmap_tags", "arguments": {}})
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) == 2

    def test_tags_filter_by_type(self, mcp_db):
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "chatmap_tags", "arguments": {"tag_type": "credential"}},
        )
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) == 1
        assert content[0]["tag_type"] == "credential"


class TestStats:
    def test_stats_returns_counts(self, mcp_db):
        resp = _rpc(mcp_db, "tools/call", {"name": "chatmap_stats", "arguments": {}})
        content = json.loads(resp["result"]["content"][0]["text"])
        assert content["sessions"] == 2
        assert content["conversations"] == 2
        assert content["messages"] == 4
        assert content["tags"] == 2


class TestSessions:
    def test_sessions_returns_all(self, mcp_db):
        resp = _rpc(mcp_db, "tools/call", {"name": "chatmap_sessions", "arguments": {}})
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) == 2
        names = {s["name"] for s in content}
        assert "session-alpha" in names
        assert "session-bravo" in names


class TestShow:
    def test_show_returns_messages_with_tags(self, mcp_db):
        # Get conversation 1 (openai)
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "chatmap_show", "arguments": {"conversation_id": 1}},
        )
        content = json.loads(resp["result"]["content"][0]["text"])
        assert len(content) == 2
        # First message should have a tag
        tagged = [m for m in content if m.get("tags")]
        assert len(tagged) >= 1


class TestDiff:
    def test_diff_compares_sessions(self, mcp_db):
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "chatmap_diff", "arguments": {"session_a": 1, "session_b": 2}},
        )
        content = json.loads(resp["result"]["content"][0]["text"])
        assert "tags_only_a" in content
        assert "tags_only_b" in content
        assert "tags_both" in content
        assert "count_diff_by_type" in content
        # Session 1 has breadcrumb, session 2 has credential — no overlap
        assert "breadcrumb" in content["tags_only_a"]
        assert "credential" in content["tags_only_b"]


class TestErrorHandling:
    def test_unknown_tool_returns_error(self, mcp_db):
        resp = _rpc(
            mcp_db,
            "tools/call",
            {"name": "nonexistent_tool", "arguments": {}},
        )
        assert "error" in resp
        assert resp["error"]["code"] == -32602
        assert "nonexistent_tool" in resp["error"]["message"]

    def test_unknown_method_returns_error(self, mcp_db):
        resp = _rpc(mcp_db, "bogus/method")
        assert "error" in resp
        assert resp["error"]["code"] == -32601

    def test_malformed_request_returns_error(self, mcp_db):
        resp = _handle_request(mcp_db, "not a dict")
        assert "error" in resp
        assert resp["error"]["code"] == -32600

    def test_missing_method_returns_error(self, mcp_db):
        resp = _handle_request(mcp_db, {"jsonrpc": "2.0", "id": 1})
        assert "error" in resp
        assert resp["error"]["code"] == -32600
