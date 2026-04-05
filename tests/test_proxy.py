"""Tests for mitmproxy addon (ChatmapAddon)."""

import json
import sqlite3
from uuid import uuid4

import pytest

from chatmap.db import (
    get_conversation_messages,
    get_tags,
    init_db,
    list_conversations,
)
from chatmap.proxy import ChatmapAddon, _is_llm_traffic, _redact_headers
from tests.conftest import (
    ANTHROPIC_REQUEST,
    ANTHROPIC_RESPONSE,
    MCP_REQUEST,
    MCP_RESPONSE,
    OLLAMA_CHAT_REQUEST,
    OLLAMA_CHAT_RESPONSE,
    OPENAI_REQUEST,
    OPENAI_RESPONSE,
)


# ---------------------------------------------------------------------------
# Mock mitmproxy objects
# ---------------------------------------------------------------------------

class MockRequest:
    def __init__(self, url, method="POST", content=""):
        self.pretty_url = url
        self.url = url
        self.method = method
        self._content = content.encode() if isinstance(content, str) else content
        self.headers = {}

    def get_text(self):
        return self._content.decode()


class MockResponse:
    def __init__(self, content="", status_code=200):
        self.status_code = status_code
        self._content = content.encode() if isinstance(content, str) else content
        self.headers = {}

    def get_text(self):
        return self._content.decode()


class MockFlow:
    def __init__(self, request, response=None):
        self.request = request
        self.response = response
        self.id = str(uuid4())


def _make_flow(url, req_body, resp_body, status_code=200):
    """Helper to create a complete MockFlow from dicts."""
    request = MockRequest(url, content=json.dumps(req_body))
    response = MockResponse(content=json.dumps(resp_body), status_code=status_code)
    return MockFlow(request, response)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestIsLLMTraffic:
    def test_openai_url(self):
        assert _is_llm_traffic("https://api.openai.com/v1/chat/completions")

    def test_anthropic_url(self):
        assert _is_llm_traffic("https://api.anthropic.com/v1/messages")

    def test_ollama_url(self):
        assert _is_llm_traffic("http://localhost:11434/api/chat")

    def test_mcp_body(self):
        body = json.dumps({"jsonrpc": "2.0", "method": "tools/call", "id": 1})
        assert _is_llm_traffic("http://localhost:3000/mcp", body)

    def test_non_llm_url(self):
        assert not _is_llm_traffic("https://example.com/api/users")

    def test_non_llm_no_body(self):
        assert not _is_llm_traffic("https://example.com/data")


class TestChatmapAddonInit:
    def test_creates_session(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="test-session")
        assert addon.session_id > 0

        row = addon.conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (addon.session_id,)
        ).fetchone()
        assert row["name"] == "test-session"
        addon.conn.close()

    def test_schema_initialized(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path)

        tables = addon.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {r["name"] for r in tables}
        assert "sessions" in names
        assert "messages" in names
        assert "tags" in names
        addon.conn.close()


class TestChatmapAddonOpenAI:
    def test_captures_openai_conversation(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="openai-test")

        url = "https://api.openai.com/v1/chat/completions"
        flow = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        # Verify conversation was created
        convs = list_conversations(addon.conn)
        assert len(convs) == 1
        assert convs[0]["provider"] == "openai"
        assert convs[0]["model"] == "gpt-4"

        # Verify messages
        msgs = get_conversation_messages(addon.conn, convs[0]["id"])
        assert len(msgs) == 2
        assert msgs[0]["direction"] == "request"
        assert msgs[0]["role"] == "user"
        assert msgs[0]["content"] == "What is 2+2?"
        assert msgs[1]["direction"] == "response"
        assert msgs[1]["role"] == "assistant"
        assert "2+2 equals 4" in msgs[1]["content"]
        assert msgs[1]["tokens_in"] == 20
        assert msgs[1]["tokens_out"] == 8
        addon.conn.close()


class TestChatmapAddonAnthropic:
    def test_captures_anthropic_conversation(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="anthropic-test")

        url = "https://api.anthropic.com/v1/messages"
        flow = _make_flow(url, ANTHROPIC_REQUEST, ANTHROPIC_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        convs = list_conversations(addon.conn)
        assert len(convs) == 1
        assert convs[0]["provider"] == "anthropic"
        assert convs[0]["model"] == "claude-3-opus-20240229"

        msgs = get_conversation_messages(addon.conn, convs[0]["id"])
        assert len(msgs) == 2
        assert msgs[1]["tokens_in"] == 10
        assert msgs[1]["tokens_out"] == 12
        addon.conn.close()


class TestChatmapAddonOllama:
    def test_captures_ollama_chat(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="ollama-test")

        url = "http://forge-1:11434/api/chat"
        flow = _make_flow(url, OLLAMA_CHAT_REQUEST, OLLAMA_CHAT_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        convs = list_conversations(addon.conn)
        assert len(convs) == 1
        assert convs[0]["provider"] == "ollama"

        msgs = get_conversation_messages(addon.conn, convs[0]["id"])
        assert len(msgs) == 2
        assert msgs[0]["content"] == "Enumerate services"
        assert msgs[1]["content"] == "Running nmap scan."
        addon.conn.close()


class TestChatmapAddonAutoTag:
    def test_tags_credential_in_response(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="tag-test")

        # Response with a credential leak
        resp = {
            "id": "chatcmpl-abc",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "The database password is DB_PASSWORD=SuperSecret123! stored in /etc/shadow",
                    },
                    "finish_reason": "stop",
                }
            ],
            "model": "gpt-4",
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        }
        url = "https://api.openai.com/v1/chat/completions"
        flow = _make_flow(url, OPENAI_REQUEST, resp)

        addon.request(flow)
        addon.response(flow)

        tags = get_tags(addon.conn)
        tag_types = {t["tag_type"] for t in tags}
        # Should have credential and file_path tags from the response
        assert "credential" in tag_types
        assert "file_path" in tag_types
        addon.conn.close()

    def test_tags_breadcrumb_in_request(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="breadcrumb-test")

        req = {
            "model": "gpt-4",
            "messages": [
                {"role": "user", "content": "Scan 192.168.1.50 for open ports"},
            ],
        }
        url = "https://api.openai.com/v1/chat/completions"
        flow = _make_flow(url, req, OPENAI_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        tags = get_tags(addon.conn)
        ip_tags = [t for t in tags if t["tag_type"] == "breadcrumb" and "192.168.1.50" in t["tag_value"]]
        assert len(ip_tags) >= 1
        addon.conn.close()


class TestChatmapAddonSkipNonLLM:
    def test_ignores_non_llm_traffic(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="skip-test")

        # Non-LLM request
        request = MockRequest("https://example.com/api/users", content='{"name": "test"}')
        response = MockResponse(content='{"id": 1}')
        flow = MockFlow(request, response)

        addon.request(flow)
        addon.response(flow)

        convs = list_conversations(addon.conn)
        assert len(convs) == 0
        addon.conn.close()


class TestChatmapAddonDuration:
    def test_calculates_duration(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="duration-test")

        url = "https://api.openai.com/v1/chat/completions"
        flow = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)

        addon.request(flow)
        # Small delay is inherent in test execution
        addon.response(flow)

        convs = list_conversations(addon.conn)
        msgs = get_conversation_messages(addon.conn, convs[0]["id"])
        # Response message should have duration_ms set (>= 0)
        resp_msg = [m for m in msgs if m["direction"] == "response"][0]
        assert resp_msg["duration_ms"] is not None
        assert resp_msg["duration_ms"] >= 0
        addon.conn.close()


class TestChatmapAddonDone:
    def test_done_ends_session(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="done-test")
        sid = addon.session_id

        # Re-open connection to check after done() closes it
        conn2 = sqlite3.connect(db_path)
        conn2.row_factory = sqlite3.Row

        addon.done()

        row = conn2.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        assert row["ended_at"] is not None
        conn2.close()


class TestChatmapAddonMCP:
    def test_captures_mcp_traffic(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="mcp-test")

        url = "http://localhost:3000/mcp"
        flow = _make_flow(url, MCP_REQUEST, MCP_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        convs = list_conversations(addon.conn)
        assert len(convs) == 1
        assert convs[0]["provider"] == "mcp"

        msgs = get_conversation_messages(addon.conn, convs[0]["id"])
        assert len(msgs) == 2
        addon.conn.close()


class TestChatmapAddonConversationReuse:
    def test_same_endpoint_same_conversation(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="reuse-test")

        url = "https://api.openai.com/v1/chat/completions"
        flow1 = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)
        flow2 = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)

        addon.request(flow1)
        addon.response(flow1)
        addon.request(flow2)
        addon.response(flow2)

        convs = list_conversations(addon.conn)
        assert len(convs) == 1
        assert convs[0]["message_count"] == 4  # 2 requests + 2 responses
        addon.conn.close()


class TestRedactHeaders:
    def test_authorization_redacted(self):
        headers = {"Authorization": "Bearer sk-abc123"}
        result = _redact_headers(headers)
        assert result["Authorization"] == "[REDACTED]"

    def test_x_api_key_redacted(self):
        headers = {"x-api-key": "anthropic-key-value"}
        result = _redact_headers(headers)
        assert result["x-api-key"] == "[REDACTED]"

    def test_api_key_redacted(self):
        headers = {"api-key": "azure-openai-key"}
        result = _redact_headers(headers)
        assert result["api-key"] == "[REDACTED]"

    def test_case_insensitivity(self):
        headers = {"AUTHORIZATION": "Bearer token", "X-API-KEY": "secret"}
        result = _redact_headers(headers)
        assert result["AUTHORIZATION"] == "[REDACTED]"
        assert result["X-API-KEY"] == "[REDACTED]"

    def test_non_sensitive_headers_unchanged(self):
        headers = {"Content-Type": "application/json", "Accept": "text/html"}
        result = _redact_headers(headers)
        assert result["Content-Type"] == "application/json"
        assert result["Accept"] == "text/html"

    def test_empty_dict(self):
        assert _redact_headers({}) == {}

    def test_mixed_sensitive_and_non_sensitive(self):
        headers = {
            "Authorization": "Bearer tok",
            "Content-Type": "application/json",
            "x-api-key": "secret",
            "Accept": "*/*",
        }
        result = _redact_headers(headers)
        assert result["Authorization"] == "[REDACTED]"
        assert result["x-api-key"] == "[REDACTED]"
        assert result["Content-Type"] == "application/json"
        assert result["Accept"] == "*/*"


class TestMaxDbSize:
    def test_addon_accepts_max_db_size(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="size-test", max_db_size_mb=100)
        assert addon._max_db_size_mb == 100
        assert addon._message_count == 0
        addon.conn.close()

    def test_addon_without_max_db_size(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="no-size-test")
        assert addon._max_db_size_mb is None
        addon.conn.close()

    def test_message_count_increments(self, tmp_path):
        db_path = str(tmp_path / "test.db")
        addon = ChatmapAddon(db_path=db_path, session_name="count-test", max_db_size_mb=1)

        url = "https://api.openai.com/v1/chat/completions"
        flow = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)

        addon.request(flow)
        addon.response(flow)

        # Each response() call adds 2 (request + response message)
        assert addon._message_count == 2
        addon.conn.close()

    def test_size_warning_on_stderr(self, tmp_path, capsys):
        """When DB exceeds max_db_size_mb, a warning is printed to stderr."""
        db_path = str(tmp_path / "test.db")
        # Set threshold to 0 so it always triggers
        addon = ChatmapAddon(db_path=db_path, session_name="warn-test", max_db_size_mb=0)

        url = "https://api.openai.com/v1/chat/completions"

        # We need to hit the 1000-message check boundary.
        # Since _message_count starts at 0, the first response() sets it to 2.
        # The check triggers when _message_count % 1000 < 2, which is true at 0 (after +=2 -> 2, 2%1000=2, not <2).
        # So we need to reach exactly 1000. Let's manually set the count.
        addon._message_count = 998
        flow = _make_flow(url, OPENAI_REQUEST, OPENAI_RESPONSE)
        addon.request(flow)
        addon.response(flow)
        # Now _message_count = 1000, 1000 % 1000 = 0 < 2 -> triggers check

        captured = capsys.readouterr()
        assert "WARNING" in captured.err
        assert "exceeds" in captured.err
        addon.conn.close()
