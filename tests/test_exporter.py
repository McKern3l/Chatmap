"""Tests for markdown evidence exporter."""

import csv
import io
import json

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    insert_message,
    insert_tag,
)
from chatmap.exporter import (
    _annotate_content,
    export_conversation,
    export_csv,
    export_json,
    export_multiple,
    export_session,
)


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


class TestCodeFence:
    """Exported markdown uses 4-backtick fences to prevent breakout."""

    def test_uses_four_backtick_fence(self, populated_db):
        result = export_conversation(populated_db, 1)
        assert "````" in result
        # Should NOT use bare triple-backtick fences (only 4-backtick)
        for line in result.splitlines():
            stripped = line.strip()
            if stripped.startswith("`") and stripped.endswith("`") and set(stripped) == {"`"}:
                assert len(stripped) >= 4

    def test_content_with_triple_backticks_does_not_break_fence(self, tmp_db):
        """Message content containing ``` should be safely wrapped in ```` fences."""
        session_id = create_session(tmp_db, name="fence-test")
        conv_id = get_or_create_conversation(
            tmp_db, session_id, "https://example.com/api", "test", "test"
        )
        insert_message(
            tmp_db,
            conv_id,
            "response",
            content="Here is code:\n```python\nprint('hello')\n```",
            role="assistant",
        )
        result = export_conversation(tmp_db, conv_id)
        # The 4-backtick fences should appear before and after the content
        lines = result.splitlines()
        fence_lines = [i for i, l in enumerate(lines) if l.strip() == "````"]
        assert len(fence_lines) >= 2
        # The triple backticks in content should be between the 4-backtick fences
        first_fence = fence_lines[0]
        last_fence = fence_lines[-1]
        inner = "\n".join(lines[first_fence + 1 : last_fence])
        assert "```python" in inner


class TestExportJSON:
    def test_basic_json_export(self, populated_db):
        result = export_json(populated_db, [1])
        data = json.loads(result)
        assert "conversations" in data
        assert len(data["conversations"]) == 1
        conv = data["conversations"][0]
        assert conv["conversation_id"] == 1
        assert conv["provider"] == "openai"
        assert conv["model"] == "gpt-4"
        assert len(conv["messages"]) >= 2

    def test_json_messages_have_tags(self, populated_db):
        result = export_json(populated_db, [1])
        data = json.loads(result)
        msgs = data["conversations"][0]["messages"]
        tagged = [m for m in msgs if m["tags"]]
        assert len(tagged) >= 1
        tag = tagged[0]["tags"][0]
        assert "tag_type" in tag
        assert "tag_value" in tag

    def test_json_multiple_conversations(self, populated_db):
        result = export_json(populated_db, [1, 2, 3])
        data = json.loads(result)
        assert len(data["conversations"]) == 3

    def test_json_tag_filter(self, populated_db):
        result = export_json(populated_db, [1, 2], tag_filter="credential")
        data = json.loads(result)
        # Conversation 1 has no credential tags on messages, so no messages
        conv1 = [c for c in data["conversations"] if c["conversation_id"] == 1]
        if conv1:
            assert len(conv1[0]["messages"]) == 0
        # Conversation 2 has credential tag
        conv2 = [c for c in data["conversations"] if c["conversation_id"] == 2]
        assert len(conv2) == 1
        assert len(conv2[0]["messages"]) >= 1

    def test_json_nonexistent_conversation(self, populated_db):
        result = export_json(populated_db, [999])
        data = json.loads(result)
        assert len(data["conversations"]) == 0

    def test_json_empty_list(self, populated_db):
        result = export_json(populated_db, [])
        data = json.loads(result)
        assert data["conversations"] == []


class TestExportCSV:
    def test_basic_csv_export(self, populated_db):
        result = export_csv(populated_db, [1])
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        assert "conversation_id" in header
        assert "message_id" in header
        assert "direction" in header
        assert "tag_type" in header
        assert len(rows) >= 2  # header + at least one data row

    def test_csv_has_tag_data(self, populated_db):
        result = export_csv(populated_db, [2])
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        tag_type_idx = header.index("tag_type")
        data_rows = rows[1:]
        tagged = [r for r in data_rows if r[tag_type_idx]]
        assert len(tagged) >= 1
        assert tagged[0][tag_type_idx] == "credential"

    def test_csv_multiple_conversations(self, populated_db):
        result = export_csv(populated_db, [1, 2, 3])
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        cid_idx = header.index("conversation_id")
        conv_ids = {r[cid_idx] for r in rows[1:]}
        assert "1" in conv_ids
        assert "2" in conv_ids
        assert "3" in conv_ids

    def test_csv_tag_filter(self, populated_db):
        result = export_csv(populated_db, [1, 2], tag_filter="credential")
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        tag_type_idx = header.index("tag_type")
        data_rows = rows[1:]
        # Only credential tags should appear
        for row in data_rows:
            if row[tag_type_idx]:
                assert row[tag_type_idx] == "credential"

    def test_csv_empty_list(self, populated_db):
        result = export_csv(populated_db, [])
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        assert len(rows) == 1  # header only


class TestExportCSVNoContent:
    """Tests for CSV export with no_content flag."""

    def test_csv_no_content_omits_column(self, populated_db):
        result = export_csv(populated_db, [1], no_content=True)
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        assert "content" not in header
        assert "conversation_id" in header
        assert "tag_type" in header

    def test_csv_no_content_fewer_columns(self, populated_db):
        result_with = export_csv(populated_db, [1])
        result_without = export_csv(populated_db, [1], no_content=True)
        reader_with = csv.reader(io.StringIO(result_with))
        reader_without = csv.reader(io.StringIO(result_without))
        header_with = next(reader_with)
        header_without = next(reader_without)
        assert len(header_without) == len(header_with) - 1

    def test_csv_no_content_data_rows_correct(self, populated_db):
        result = export_csv(populated_db, [2], no_content=True)
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        # Each row should have the same number of columns as header
        for row in rows[1:]:
            assert len(row) == len(header)

    def test_csv_default_has_content(self, populated_db):
        result = export_csv(populated_db, [1])
        reader = csv.reader(io.StringIO(result))
        header = next(reader)
        assert "content" in header


class TestExportSession:
    """Tests for export_session (bulk session export)."""

    def test_export_session_markdown(self, populated_db):
        result = export_session(populated_db, 1, fmt="markdown")
        # Should contain all 3 conversations in session 1
        assert "## Conversation #1" in result
        assert "## Conversation #2" in result
        assert "## Conversation #3" in result

    def test_export_session_json(self, populated_db):
        result = export_session(populated_db, 1, fmt="json")
        data = json.loads(result)
        assert "conversations" in data
        assert len(data["conversations"]) == 3

    def test_export_session_csv(self, populated_db):
        result = export_session(populated_db, 1, fmt="csv")
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        header = rows[0]
        assert "conversation_id" in header
        data_rows = rows[1:]
        assert len(data_rows) >= 6  # At least 6 messages across 3 conversations

    def test_export_session_with_tag_filter(self, populated_db):
        result = export_session(populated_db, 1, tag_filter="credential", fmt="json")
        data = json.loads(result)
        # Only conversation 2 has credential tags with messages
        convs_with_msgs = [c for c in data["conversations"] if c["messages"]]
        assert len(convs_with_msgs) >= 1

    def test_export_empty_session(self, tmp_db):
        sid = create_session(tmp_db, name="empty-export")
        result = export_session(tmp_db, sid, fmt="markdown")
        assert result == ""

    def test_export_empty_session_json(self, tmp_db):
        sid = create_session(tmp_db, name="empty-export")
        result = export_session(tmp_db, sid, fmt="json")
        data = json.loads(result)
        assert data["conversations"] == []

    def test_export_empty_session_csv(self, tmp_db):
        sid = create_session(tmp_db, name="empty-export")
        result = export_session(tmp_db, sid, fmt="csv")
        reader = csv.reader(io.StringIO(result))
        rows = list(reader)
        assert len(rows) == 1  # header only

    def test_export_nonexistent_session(self, tmp_db):
        result = export_session(tmp_db, 9999, fmt="markdown")
        assert result == ""
