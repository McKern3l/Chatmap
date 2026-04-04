"""Tests for conversation importer."""

import json

import pytest

from chatmap.db import get_conversation_messages, get_tags, list_conversations
from chatmap.importer import _detect_format, import_file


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
