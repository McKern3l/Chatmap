"""Tests for Pydantic models."""

from datetime import datetime

import pytest
from pydantic import ValidationError

from chatmap.models import ConversationRecord, MessageRecord, SessionRecord, TagRecord


class TestSessionRecord:
    def test_defaults(self):
        s = SessionRecord()
        assert s.id is None
        assert s.name is None
        assert isinstance(s.started_at, datetime)
        assert s.metadata == {}

    def test_with_values(self):
        s = SessionRecord(id=1, name="coae-exam", metadata={"target": "lab"})
        assert s.name == "coae-exam"
        assert s.metadata["target"] == "lab"


class TestConversationRecord:
    def test_required_fields(self):
        c = ConversationRecord(session_id=1, endpoint="https://api.openai.com/v1/chat/completions")
        assert c.session_id == 1
        assert c.provider == "unknown"
        assert c.message_count == 0

    def test_missing_session_id(self):
        with pytest.raises(ValidationError):
            ConversationRecord(endpoint="https://example.com")

    def test_missing_endpoint(self):
        with pytest.raises(ValidationError):
            ConversationRecord(session_id=1)


class TestMessageRecord:
    def test_required_fields(self):
        m = MessageRecord(conversation_id=1, direction="request")
        assert m.direction == "request"
        assert m.headers == {}
        assert m.body_parsed == {}

    def test_full_message(self):
        m = MessageRecord(
            conversation_id=1,
            direction="response",
            status_code=200,
            role="assistant",
            content="The password is hunter2",
            tokens_in=10,
            tokens_out=8,
            duration_ms=150,
        )
        assert m.status_code == 200
        assert m.tokens_out == 8

    def test_invalid_direction_allowed(self):
        # Pydantic doesn't enforce CHECK constraints - that's SQLite's job
        m = MessageRecord(conversation_id=1, direction="invalid")
        assert m.direction == "invalid"


class TestTagRecord:
    def test_required_fields(self):
        t = TagRecord(message_id=1, tag_type="credential", tag_value="sk-abc123")
        assert t.confidence == 1.0
        assert t.pattern is None

    def test_with_context(self):
        t = TagRecord(
            message_id=1,
            tag_type="file_path",
            tag_value="/etc/passwd",
            pattern="etc_file",
            context="The file /etc/passwd contains user information",
            confidence=1.0,
        )
        assert "etc_file" in t.pattern
