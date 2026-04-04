"""Tests for markdown evidence exporter."""

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    insert_message,
    insert_tag,
)
from chatmap.exporter import _annotate_content, export_conversation, export_multiple


class TestAnnotateContent:
    def test_single_tag_annotation(self):
        content = "DB_PASSWORD=hunter2"
        tags = [{"tag_type": "credential", "tag_value": "DB_PASSWORD=hunter2", "pattern": "password_assignment"}]
        result = _annotate_content(content, tags)
        assert "\u2190 [credential: password_assignment]" in result

    def test_no_tags_returns_content(self):
        assert _annotate_content("hello world", []) == "hello world"

    def test_empty_content_returns_empty(self):
        assert _annotate_content("", [{"tag_type": "x", "tag_value": "y", "pattern": "z"}]) == ""

    def test_tag_value_not_in_content(self):
        content = "nothing here"
        tags = [{"tag_type": "credential", "tag_value": "secret123", "pattern": "key"}]
        result = _annotate_content(content, tags)
        assert result == "nothing here"

    def test_multiple_tags_on_different_lines(self):
        content = "/etc/passwd has entries\nDB_PASSWORD=hunter2"
        tags = [
            {"tag_type": "file_path", "tag_value": "/etc/passwd", "pattern": "etc_file"},
            {"tag_type": "credential", "tag_value": "DB_PASSWORD=hunter2", "pattern": "password_assignment"},
        ]
        result = _annotate_content(content, tags)
        assert "\u2190 [file_path: etc_file]" in result
        assert "\u2190 [credential: password_assignment]" in result


class TestExportConversation:
    def test_basic_export(self, populated_db):
        result = export_conversation(populated_db, 1)
        assert "## Conversation #1" in result
        assert "openai" in result
        assert "gpt-4" in result
        assert "test-session" in result
        assert "Message 1" in result
        assert "Message 2" in result

    def test_tags_detected_section(self, populated_db):
        result = export_conversation(populated_db, 1)
        assert "### Tags Detected" in result
        assert "file_path" in result
        assert "/etc/passwd" in result

    def test_nonexistent_conversation(self, populated_db):
        result = export_conversation(populated_db, 999)
        assert "not found" in result

    def test_tag_filter_includes_matching(self, populated_db):
        # Conversation 2 has a credential tag on message 4 (response).
        result = export_conversation(populated_db, 2, tag_filter="credential")
        assert "credential" in result
        assert "DB_PASSWORD=hunter2" in result

    def test_tag_filter_excludes_unmatched(self, populated_db):
        # Conversation 1 has file_path tags, not credential.
        result = export_conversation(populated_db, 1, tag_filter="credential")
        # No messages should appear since none have credential tags.
        assert "Message 1" not in result

    def test_inline_annotation_in_message(self, populated_db):
        # Conversation 2: response has DB_PASSWORD=hunter2 tagged as credential.
        result = export_conversation(populated_db, 2)
        assert "\u2190 [credential: password_assignment]" in result

    def test_header_format(self, populated_db):
        result = export_conversation(populated_db, 3)
        assert "ollama" in result
        assert "blackrainbow:v0.1" in result
        assert "---" in result

    def test_empty_conversation(self, tmp_db):
        session_id = create_session(tmp_db, name="empty-session")
        conv_id = get_or_create_conversation(
            tmp_db, session_id, "https://empty.example.com", None, "test"
        )
        result = export_conversation(tmp_db, conv_id)
        assert f"## Conversation #{conv_id}" in result
        assert "Messages:" in result


class TestExportMultiple:
    def test_multiple_conversations(self, populated_db):
        result = export_multiple(populated_db, [1, 2])
        assert "## Conversation #1" in result
        assert "## Conversation #2" in result

    def test_multiple_with_tag_filter(self, populated_db):
        result = export_multiple(populated_db, [1, 2, 3], tag_filter="credential")
        # Only conversation 2 has credential tags with messages.
        assert "## Conversation #2" in result
        assert "DB_PASSWORD=hunter2" in result

    def test_empty_list(self, populated_db):
        result = export_multiple(populated_db, [])
        assert result == ""

    def test_single_in_list(self, populated_db):
        result = export_multiple(populated_db, [3])
        assert "## Conversation #3" in result
        assert "10.0.0.1" in result
