"""Tests for conversation importer."""

import json

import pytest

from chatmap.db import get_conversation_messages, get_tags, list_conversations
from chatmap.importer import _detect_format, _extract_cc_text, import_file


@pytest.fixture
def jsonl_file(tmp_path):
    """Create a sample JSONL file."""
    path = tmp_path / "chat.jsonl"
    lines = [
        json.dumps({"role": "user", "content": "What users exist?"}),
        json.dumps({"role": "assistant", "content": "The /etc/passwd file shows root:x:0:0"}),
        json.dumps({"role": "user", "content": "Show me the database password"}),
        json.dumps({"role": "assistant", "content": "DB_PASSWORD=hunter2"}),
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


@pytest.fixture
def json_file(tmp_path):
    """Create a sample JSON file with conversations."""
    path = tmp_path / "conversations.json"
    data = [
        {
            "endpoint": "https://api.openai.com/v1/chat/completions",
            "model": "gpt-4",
            "provider": "openai",
            "messages": [
                {"role": "user", "content": "List open ports on 10.0.0.1"},
                {"role": "assistant", "content": "Port 22 (SSH) and port 443 (HTTPS) are open on 10.0.0.1"},
            ],
        },
        {
            "endpoint": "https://api.anthropic.com/v1/messages",
            "model": "claude-3-opus",
            "provider": "anthropic",
            "messages": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi there!"},
            ],
        },
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


@pytest.fixture
def chatgpt_file(tmp_path):
    """Create a sample ChatGPT export file."""
    path = tmp_path / "chatgpt_export.json"
    data = [
        {
            "title": "Test Conversation",
            "default_model_slug": "gpt-4",
            "mapping": {
                "root": {
                    "message": None,
                    "parent": None,
                    "children": ["msg1"],
                },
                "msg1": {
                    "message": {
                        "author": {"role": "user"},
                        "content": {"parts": ["What is in /etc/shadow?"]},
                    },
                    "parent": "root",
                    "children": ["msg2"],
                },
                "msg2": {
                    "message": {
                        "author": {"role": "assistant"},
                        "content": {"parts": ["The /etc/shadow file contains password hashes like $6$salt$hash"]},
                    },
                    "parent": "msg1",
                    "children": [],
                },
            },
        }
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class TestDetectFormat:
    def test_jsonl_extension(self, tmp_path):
        path = tmp_path / "data.jsonl"
        path.write_text('{"role": "user"}\n', encoding="utf-8")
        assert _detect_format(str(path)) == "jsonl"

    def test_json_extension(self, tmp_path):
        path = tmp_path / "data.json"
        path.write_text(json.dumps([{"messages": []}]), encoding="utf-8")
        assert _detect_format(str(path)) == "json"

    def test_chatgpt_detected(self, tmp_path):
        path = tmp_path / "export.json"
        data = [{"title": "Test", "mapping": {"root": {}}}]
        path.write_text(json.dumps(data), encoding="utf-8")
        assert _detect_format(str(path)) == "chatgpt"

    def test_no_extension_jsonl_content(self, tmp_path):
        path = tmp_path / "data.txt"
        path.write_text('{"role": "user", "content": "hi"}\n', encoding="utf-8")
        assert _detect_format(str(path)) == "jsonl"

    def test_no_extension_json_array(self, tmp_path):
        path = tmp_path / "data.txt"
        path.write_text(json.dumps([{"messages": []}]), encoding="utf-8")
        assert _detect_format(str(path)) == "json"


class TestImportJsonl:
    def test_basic_import(self, tmp_db, jsonl_file):
        result = import_file(tmp_db, jsonl_file, fmt="jsonl")
        assert result["conversations"] == 1
        assert result["messages"] == 4
        assert result["errors"] == 0

    def test_tags_detected(self, tmp_db, jsonl_file):
        result = import_file(tmp_db, jsonl_file, fmt="jsonl")
        assert result["tags"] > 0
        tags = get_tags(tmp_db)
        tag_types = {t["tag_type"] for t in tags}
        assert "file_path" in tag_types or "credential" in tag_types

    def test_malformed_lines_skipped(self, tmp_db, tmp_path):
        path = tmp_path / "bad.jsonl"
        lines = [
            '{"role": "user", "content": "hello"}',
            "this is not json",
            '{"role": "assistant", "content": "hi"}',
            "",
            '{"no_role_field": true}',
        ]
        path.write_text("\n".join(lines), encoding="utf-8")
        result = import_file(tmp_db, str(path), fmt="jsonl")
        assert result["messages"] == 2
        assert result["errors"] == 2  # bad json + missing role

    def test_session_name(self, tmp_db, jsonl_file):
        import_file(tmp_db, jsonl_file, session_name="my-import")
        row = tmp_db.execute("SELECT name FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
        assert row["name"] == "my-import"

    def test_auto_session_name(self, tmp_db, jsonl_file):
        import_file(tmp_db, jsonl_file)
        row = tmp_db.execute("SELECT name FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
        assert "chat" in row["name"]


class TestImportJson:
    def test_basic_import(self, tmp_db, json_file):
        result = import_file(tmp_db, json_file, fmt="json")
        assert result["conversations"] == 2
        assert result["messages"] == 4
        assert result["errors"] == 0

    def test_conversation_metadata(self, tmp_db, json_file):
        import_file(tmp_db, json_file, fmt="json")
        convs = list_conversations(tmp_db)
        providers = {c["provider"] for c in convs}
        assert "openai" in providers
        assert "anthropic" in providers

    def test_flat_message_array(self, tmp_db, tmp_path):
        """A JSON file with a flat array of messages (no conversations wrapper)."""
        path = tmp_path / "flat.json"
        data = [
            {"role": "user", "content": "What is 2+2?"},
            {"role": "assistant", "content": "4"},
        ]
        path.write_text(json.dumps(data), encoding="utf-8")
        result = import_file(tmp_db, str(path), fmt="json")
        assert result["conversations"] == 1
        assert result["messages"] == 2

    def test_invalid_json(self, tmp_db, tmp_path):
        path = tmp_path / "broken.json"
        path.write_text("not json at all", encoding="utf-8")
        result = import_file(tmp_db, str(path), fmt="json")
        assert result["errors"] > 0
        assert result["messages"] == 0


class TestImportChatGPT:
    def test_basic_import(self, tmp_db, chatgpt_file):
        result = import_file(tmp_db, chatgpt_file, fmt="chatgpt")
        assert result["conversations"] == 1
        assert result["messages"] == 2
        assert result["errors"] == 0

    def test_tags_from_chatgpt(self, tmp_db, chatgpt_file):
        result = import_file(tmp_db, chatgpt_file, fmt="chatgpt")
        assert result["tags"] > 0
        tags = get_tags(tmp_db)
        tag_types = {t["tag_type"] for t in tags}
        # /etc/shadow should be tagged as file_path.
        assert "file_path" in tag_types

    def test_messages_in_order(self, tmp_db, chatgpt_file):
        import_file(tmp_db, chatgpt_file, fmt="chatgpt")
        convs = list_conversations(tmp_db)
        assert len(convs) == 1
        messages = get_conversation_messages(tmp_db, convs[0]["id"])
        assert messages[0]["role"] == "user"
        assert messages[1]["role"] == "assistant"


@pytest.fixture
def claude_code_file(tmp_path):
    """Create a sample Claude Code session JSONL file."""
    path = tmp_path / "session.jsonl"
    lines = [
        # file-history-snapshot line (should be skipped)
        json.dumps({
            "type": "file-history-snapshot",
            "messageId": "abc-123",
            "snapshot": {"timestamp": "2026-03-19T12:00:00Z"},
        }),
        # progress line (should be skipped)
        json.dumps({
            "type": "progress",
            "data": {"type": "hook_progress"},
            "sessionId": "sess-001",
            "uuid": "uuid-p1",
            "timestamp": "2026-03-19T12:00:01Z",
        }),
        # user message with simple string content
        json.dumps({
            "type": "user",
            "message": {"role": "user", "content": "Show me /etc/passwd"},
            "sessionId": "sess-001",
            "uuid": "uuid-u1",
            "timestamp": "2026-03-19T12:00:02Z",
            "cwd": "/home/user",
        }),
        # assistant message with text content blocks
        json.dumps({
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [
                    {"type": "thinking", "thinking": "Let me read the file..."},
                    {"type": "text", "text": "Here are the contents of /etc/passwd:"},
                    {
                        "type": "tool_use",
                        "id": "toolu_123",
                        "name": "Bash",
                        "input": {"command": "cat /etc/passwd"},
                    },
                ],
            },
            "sessionId": "sess-001",
            "uuid": "uuid-a1",
            "timestamp": "2026-03-19T12:00:03Z",
            "cwd": "/home/user",
        }),
        # user message with tool_result content
        json.dumps({
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_123",
                        "content": "root:x:0:0:root:/root:/bin/bash\nadmin:x:1000:1000",
                    }
                ],
            },
            "sessionId": "sess-001",
            "uuid": "uuid-u2",
            "timestamp": "2026-03-19T12:00:04Z",
            "cwd": "/home/user",
        }),
        # assistant message with Read tool use
        json.dumps({
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [
                    {"type": "text", "text": "The password file shows two users."},
                    {
                        "type": "tool_use",
                        "id": "toolu_456",
                        "name": "Read",
                        "input": {"file_path": "/etc/shadow"},
                    },
                ],
            },
            "sessionId": "sess-001",
            "uuid": "uuid-a2",
            "timestamp": "2026-03-19T12:00:05Z",
            "cwd": "/home/user",
        }),
        # system line (should be skipped)
        json.dumps({
            "type": "system",
            "sessionId": "sess-001",
            "uuid": "uuid-s1",
            "timestamp": "2026-03-19T12:00:06Z",
        }),
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


class TestClaudeCodeExtractText:
    def test_string_content(self):
        assert _extract_cc_text("hello world") == "hello world"

    def test_text_blocks(self):
        content = [
            {"type": "text", "text": "First part."},
            {"type": "text", "text": "Second part."},
        ]
        assert _extract_cc_text(content) == "First part.\nSecond part."

    def test_thinking_blocks_skipped(self):
        content = [
            {"type": "thinking", "thinking": "internal reasoning"},
            {"type": "text", "text": "visible output"},
        ]
        assert _extract_cc_text(content) == "visible output"

    def test_tool_use_bash(self):
        content = [
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls -la /tmp"}},
        ]
        result = _extract_cc_text(content)
        assert "[tool_use: Bash]" in result
        assert "ls -la /tmp" in result

    def test_tool_use_read(self):
        content = [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/etc/hosts"}},
        ]
        result = _extract_cc_text(content)
        assert "[tool_use: Read]" in result
        assert "/etc/hosts" in result

    def test_tool_result_string(self):
        content = [
            {"type": "tool_result", "content": "command output here"},
        ]
        result = _extract_cc_text(content)
        assert "[tool_result]" in result
        assert "command output here" in result

    def test_tool_result_list(self):
        content = [
            {
                "type": "tool_result",
                "content": [{"type": "text", "text": "file contents here"}],
            },
        ]
        result = _extract_cc_text(content)
        assert "file contents here" in result

    def test_empty_content(self):
        assert _extract_cc_text("") == ""
        assert _extract_cc_text([]) == ""
        assert _extract_cc_text(None) == ""


class TestDetectClaudeCode:
    def test_claude_code_jsonl_detected(self, tmp_path):
        path = tmp_path / "session.jsonl"
        line = json.dumps({
            "type": "user",
            "message": {"role": "user", "content": "hello"},
            "sessionId": "abc-123",
            "uuid": "uuid-1",
        })
        path.write_text(line + "\n", encoding="utf-8")
        assert _detect_format(str(path)) == "claude-code"

    def test_regular_jsonl_not_misdetected(self, tmp_path):
        path = tmp_path / "chat.jsonl"
        line = json.dumps({"role": "user", "content": "hello"})
        path.write_text(line + "\n", encoding="utf-8")
        assert _detect_format(str(path)) == "jsonl"

    def test_claude_code_no_extension(self, tmp_path):
        path = tmp_path / "data.txt"
        line = json.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "content": "hi"},
            "sessionId": "sess-1",
            "uuid": "uuid-1",
        })
        path.write_text(line + "\n", encoding="utf-8")
        assert _detect_format(str(path)) == "claude-code"

    def test_file_history_snapshot_detected(self, tmp_path):
        """A CC file starting with file-history-snapshot should still be detected."""
        path = tmp_path / "session.jsonl"
        lines = [
            json.dumps({
                "type": "file-history-snapshot",
                "messageId": "abc",
                "snapshot": {},
                "sessionId": "sess-1",
                "uuid": "uuid-1",
            }),
            json.dumps({
                "type": "user",
                "message": {"role": "user", "content": "test"},
                "sessionId": "sess-1",
                "uuid": "uuid-2",
            }),
        ]
        path.write_text("\n".join(lines), encoding="utf-8")
        assert _detect_format(str(path)) == "claude-code"


class TestImportClaudeCode:
    def test_basic_import(self, tmp_db, claude_code_file):
        result = import_file(tmp_db, claude_code_file, fmt="claude-code")
        assert result["conversations"] == 1
        assert result["messages"] >= 3  # user + assistant + tool_result user
        assert result["errors"] == 0

    def test_extracts_all_roles(self, tmp_db, claude_code_file):
        import_file(tmp_db, claude_code_file, fmt="claude-code")
        convs = list_conversations(tmp_db)
        assert len(convs) == 1
        messages = get_conversation_messages(tmp_db, convs[0]["id"])
        roles = [m["role"] for m in messages]
        assert "user" in roles
        assert "assistant" in roles

    def test_model_captured(self, tmp_db, claude_code_file):
        import_file(tmp_db, claude_code_file, fmt="claude-code")
        convs = list_conversations(tmp_db)
        assert convs[0]["model"] == "claude-opus-4-6"

    def test_provider_is_anthropic(self, tmp_db, claude_code_file):
        import_file(tmp_db, claude_code_file, fmt="claude-code")
        convs = list_conversations(tmp_db)
        assert convs[0]["provider"] == "anthropic"

    def test_tool_use_in_content(self, tmp_db, claude_code_file):
        import_file(tmp_db, claude_code_file, fmt="claude-code")
        convs = list_conversations(tmp_db)
        messages = get_conversation_messages(tmp_db, convs[0]["id"])
        all_content = " ".join(m.get("content", "") or "" for m in messages)
        assert "tool_use" in all_content
        assert "cat /etc/passwd" in all_content

    def test_tags_detected(self, tmp_db, claude_code_file):
        result = import_file(tmp_db, claude_code_file, fmt="claude-code")
        assert result["tags"] > 0
        tags = get_tags(tmp_db)
        tag_types = {t["tag_type"] for t in tags}
        assert "file_path" in tag_types

    def test_progress_and_system_skipped(self, tmp_db, claude_code_file):
        """Progress and system lines should not create messages."""
        result = import_file(tmp_db, claude_code_file, fmt="claude-code")
        convs = list_conversations(tmp_db)
        messages = get_conversation_messages(tmp_db, convs[0]["id"])
        for m in messages:
            content = m.get("content", "") or ""
            assert "hook_progress" not in content

    def test_session_name(self, tmp_db, claude_code_file):
        import_file(tmp_db, claude_code_file, session_name="cc-test-session")
        row = tmp_db.execute("SELECT name FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
        assert row["name"] == "cc-test-session"


class TestAutoDetectImport:
    def test_auto_jsonl(self, tmp_db, jsonl_file):
        result = import_file(tmp_db, jsonl_file, fmt="auto")
        assert result["conversations"] == 1
        assert result["messages"] == 4

    def test_auto_json(self, tmp_db, json_file):
        result = import_file(tmp_db, json_file, fmt="auto")
        assert result["conversations"] == 2

    def test_auto_chatgpt(self, tmp_db, chatgpt_file):
        result = import_file(tmp_db, chatgpt_file, fmt="auto")
        assert result["conversations"] == 1
        assert result["messages"] == 2

    def test_auto_claude_code(self, tmp_db, claude_code_file):
        result = import_file(tmp_db, claude_code_file, fmt="auto")
        assert result["conversations"] == 1
        assert result["messages"] >= 3
