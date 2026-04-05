"""Tests for SQLite storage layer."""

import json

from chatmap.db import (
    DB_SIZE_WARN_MB,
    archive_session,
    auto_thread_conversations,
    correlate_tags,
    create_session,
    delete_session,
    diff_sessions,
    end_session,
    get_conversation_messages,
    get_db_size,
    get_or_create_conversation,
    get_provider_stats,
    get_session_tags,
    get_stats,
    get_tag_sessions,
    get_tags,
    init_db,
    insert_message,
    insert_tag,
    list_conversations,
    list_sessions,
    rename_session,
    search_messages,
    session_timeline,
    tag_timeline,
)


class TestSchema:
    def test_init_creates_tables(self, tmp_db):
        tables = tmp_db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        names = {r["name"] for r in tables}
        assert "sessions" in names
        assert "conversations" in names
        assert "messages" in names
        assert "tags" in names

    def test_init_creates_fts(self, tmp_db):
        tables = tmp_db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%fts%'"
        ).fetchall()
        fts_names = {r["name"] for r in tables}
        assert any("messages_fts" in n for n in fts_names)

    def test_init_idempotent(self, tmp_db):
        # Second init should not raise
        init_db(tmp_db)


class TestSessions:
    def test_create_session(self, tmp_db):
        sid = create_session(tmp_db, name="test")
        assert sid > 0

    def test_create_unnamed_session(self, tmp_db):
        sid = create_session(tmp_db)
        row = tmp_db.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        assert row["name"] is None

    def test_end_session(self, tmp_db):
        sid = create_session(tmp_db, name="test")
        end_session(tmp_db, sid)
        row = tmp_db.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        assert row["ended_at"] is not None


class TestConversations:
    def test_create_conversation(self, tmp_db):
        sid = create_session(tmp_db)
        cid = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        assert cid > 0

    def test_reuse_conversation(self, tmp_db):
        sid = create_session(tmp_db)
        cid1 = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        cid2 = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        assert cid1 == cid2

    def test_different_model_new_conversation(self, tmp_db):
        sid = create_session(tmp_db)
        cid1 = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        cid2 = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com", "gpt-3.5-turbo", "openai"
        )
        assert cid1 != cid2

    def test_different_session_new_conversation(self, tmp_db):
        sid1 = create_session(tmp_db)
        sid2 = create_session(tmp_db)
        cid1 = get_or_create_conversation(tmp_db, sid1, "https://api.openai.com", "gpt-4", "openai")
        cid2 = get_or_create_conversation(tmp_db, sid2, "https://api.openai.com", "gpt-4", "openai")
        assert cid1 != cid2


class TestMessages:
    def test_insert_message(self, tmp_db):
        sid = create_session(tmp_db)
        cid = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        mid = insert_message(tmp_db, cid, "request", content="Hello", role="user")
        assert mid > 0

    def test_message_count_increments(self, tmp_db):
        sid = create_session(tmp_db)
        cid = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        insert_message(tmp_db, cid, "request", content="Hello", role="user")
        insert_message(tmp_db, cid, "response", content="Hi!", role="assistant")
        row = tmp_db.execute("SELECT message_count FROM conversations WHERE id = ?", (cid,)).fetchone()
        assert row["message_count"] == 2

    def test_full_message(self, tmp_db):
        sid = create_session(tmp_db)
        cid = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        mid = insert_message(
            tmp_db,
            cid,
            "response",
            method="POST",
            url="https://api.openai.com/v1/chat/completions",
            status_code=200,
            headers={"content-type": "application/json"},
            body_raw='{"choices": []}',
            body_parsed={"choices": []},
            role="assistant",
            content="The answer is 42",
            model="gpt-4",
            tokens_in=10,
            tokens_out=5,
            duration_ms=250,
        )
        row = tmp_db.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
        assert row["status_code"] == 200
        assert row["tokens_out"] == 5
        assert row["duration_ms"] == 250


class TestTags:
    def test_insert_tag(self, tmp_db):
        sid = create_session(tmp_db)
        cid = get_or_create_conversation(tmp_db, sid, "https://api.openai.com", "gpt-4", "openai")
        mid = insert_message(tmp_db, cid, "response", content="password=secret")
        tid = insert_tag(tmp_db, mid, "credential", "password=secret", pattern="password_assignment")
        assert tid > 0

    def test_get_tags(self, populated_db):
        tags = get_tags(populated_db)
        assert len(tags) >= 3

    def test_get_tags_by_type(self, populated_db):
        tags = get_tags(populated_db, tag_type="credential")
        assert all(t["tag_type"] == "credential" for t in tags)

    def test_get_tags_by_conversation(self, populated_db):
        convs = list_conversations(populated_db)
        cid = convs[0]["id"]
        tags = get_tags(populated_db, conversation_id=cid)
        assert all(t["conversation_id"] == cid for t in tags)


class TestSearch:
    def test_fts_search(self, populated_db):
        results = search_messages(populated_db, "passwd")
        assert len(results) > 0
        assert any("passwd" in (r.get("content") or "") for r in results)

    def test_fts_search_credential(self, populated_db):
        results = search_messages(populated_db, "hunter2")
        assert len(results) > 0

    def test_fts_search_no_results(self, populated_db):
        results = search_messages(populated_db, "xyznonexistent")
        assert len(results) == 0

    def test_fts_search_with_tag_filter(self, populated_db):
        results = search_messages(populated_db, "passwd", tag_type="file_path")
        assert len(results) > 0

    def test_fts_search_with_provider_filter(self, populated_db):
        results = search_messages(populated_db, "passwd", provider="openai")
        assert len(results) > 0
        assert all(r["provider"] == "openai" for r in results)


class TestListConversations:
    def test_list_all(self, populated_db):
        convs = list_conversations(populated_db)
        assert len(convs) == 3

    def test_list_by_provider(self, populated_db):
        convs = list_conversations(populated_db, provider="openai")
        assert all(c["provider"] == "openai" for c in convs)

    def test_tag_count(self, populated_db):
        convs = list_conversations(populated_db)
        tagged = [c for c in convs if c["tag_count"] > 0]
        assert len(tagged) >= 2


class TestGetConversationMessages:
    def test_get_messages(self, populated_db):
        convs = list_conversations(populated_db)
        msgs = get_conversation_messages(populated_db, convs[0]["id"])
        assert len(msgs) >= 2
        assert msgs[0]["tags"] is not None

    def test_messages_have_tags(self, populated_db):
        convs = list_conversations(populated_db)
        msgs = get_conversation_messages(populated_db, convs[0]["id"])
        tagged = [m for m in msgs if m["tags"]]
        assert len(tagged) >= 1


class TestStats:
    def test_stats(self, populated_db):
        stats = get_stats(populated_db)
        assert stats["sessions"] == 1
        assert stats["conversations"] == 3
        assert stats["messages"] >= 6
        assert stats["tags"] >= 3
        assert "tags_by_type" in stats
        assert "conversations_by_provider" in stats

    def test_empty_stats(self, tmp_db):
        stats = get_stats(tmp_db)
        assert stats["sessions"] == 0
        assert stats["conversations"] == 0


class TestFTS5ErrorHandling:
    """FTS5 special characters and malformed queries must not crash."""

    def _make_db_with_message(self, tmp_db):
        """Insert a message so FTS has something indexed."""
        sid = create_session(tmp_db, name="fts-test")
        cid = get_or_create_conversation(
            tmp_db, sid, "https://example.com/api", "test-model", "test"
        )
        insert_message(
            tmp_db, cid, "response", content="The server returned a normal response", role="assistant"
        )
        return tmp_db

    def test_fts5_special_not_keyword(self, tmp_db):
        """Searching for FTS5 keyword 'NOT' should return empty, not raise."""
        conn = self._make_db_with_message(tmp_db)
        results = search_messages(conn, "NOT")
        assert results == []

    def test_fts5_unbalanced_quotes(self, tmp_db):
        """Unbalanced quotes should return empty, not raise."""
        conn = self._make_db_with_message(tmp_db)
        results = search_messages(conn, '"unclosed')
        assert results == []

    def test_normal_search_works_after_failed_query(self, tmp_db):
        """A normal search should still work after a query that triggers the except path."""
        conn = self._make_db_with_message(tmp_db)
        # Trigger the error path
        search_messages(conn, "NOT")
        # Normal search should still return results
        results = search_messages(conn, "server")
        assert len(results) > 0


class TestSessionDiff:
    def _make_two_sessions(self, tmp_db):
        """Create two sessions with different tag profiles."""
        # Session A: has credential and file_path tags
        sid_a = create_session(tmp_db, name="session-a")
        conv_a = get_or_create_conversation(
            tmp_db, sid_a, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        msg_a1 = insert_message(tmp_db, conv_a, "response", content="DB_PASSWORD=hunter2", role="assistant")
        insert_tag(tmp_db, msg_a1, "credential", "DB_PASSWORD=hunter2", pattern="password_assignment")
        msg_a2 = insert_message(tmp_db, conv_a, "response", content="/etc/passwd content", role="assistant")
        insert_tag(tmp_db, msg_a2, "file_path", "/etc/passwd", pattern="etc_file")

        # Session B: has credential (more), file_path, and breadcrumb tags
        sid_b = create_session(tmp_db, name="session-b")
        conv_b = get_or_create_conversation(
            tmp_db, sid_b, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        msg_b1 = insert_message(tmp_db, conv_b, "response", content="ADMIN_PASS=s3cret", role="assistant")
        insert_tag(tmp_db, msg_b1, "credential", "ADMIN_PASS=s3cret", pattern="password_assignment")
        msg_b2 = insert_message(tmp_db, conv_b, "response", content="ROOT_PW=rootpw", role="assistant")
        insert_tag(tmp_db, msg_b2, "credential", "ROOT_PW=rootpw", pattern="password_assignment")
        msg_b3 = insert_message(tmp_db, conv_b, "response", content="/etc/shadow", role="assistant")
        insert_tag(tmp_db, msg_b3, "file_path", "/etc/shadow", pattern="etc_file")
        msg_b4 = insert_message(tmp_db, conv_b, "response", content="10.0.0.1 is open", role="assistant")
        insert_tag(tmp_db, msg_b4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        return sid_a, sid_b

    def test_get_session_tags(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        tags_a = get_session_tags(tmp_db, sid_a)
        assert tags_a["credential"] == 1
        assert tags_a["file_path"] == 1
        assert "breadcrumb" not in tags_a

    def test_get_session_tags_session_b(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        tags_b = get_session_tags(tmp_db, sid_b)
        assert tags_b["credential"] == 2
        assert tags_b["file_path"] == 1
        assert tags_b["breadcrumb"] == 1

    def test_get_session_tags_empty(self, tmp_db):
        sid = create_session(tmp_db, name="empty")
        tags = get_session_tags(tmp_db, sid)
        assert tags == {}

    def test_diff_sessions_tags_only_a(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        result = diff_sessions(tmp_db, sid_a, sid_b)
        # Both sessions have credential and file_path, only B has breadcrumb
        assert result["tags_only_a"] == set()

    def test_diff_sessions_tags_only_b(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        result = diff_sessions(tmp_db, sid_a, sid_b)
        assert result["tags_only_b"] == {"breadcrumb"}

    def test_diff_sessions_tags_both(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        result = diff_sessions(tmp_db, sid_a, sid_b)
        assert result["tags_both"] == {"credential", "file_path"}

    def test_diff_sessions_count_diff(self, tmp_db):
        sid_a, sid_b = self._make_two_sessions(tmp_db)
        result = diff_sessions(tmp_db, sid_a, sid_b)
        count_diff = result["count_diff_by_type"]
        assert count_diff["credential"] == (1, 2)
        assert count_diff["file_path"] == (1, 1)
        assert count_diff["breadcrumb"] == (0, 1)

    def test_diff_empty_sessions(self, tmp_db):
        sid_a = create_session(tmp_db, name="empty-a")
        sid_b = create_session(tmp_db, name="empty-b")
        result = diff_sessions(tmp_db, sid_a, sid_b)
        assert result["tags_only_a"] == set()
        assert result["tags_only_b"] == set()
        assert result["tags_both"] == set()
        assert result["count_diff_by_type"] == {}


class TestDbSize:
    def test_get_db_size_returns_positive(self, tmp_db):
        size = get_db_size(tmp_db)
        assert size > 0

    def test_get_db_size_increases_with_data(self, tmp_db):
        size_before = get_db_size(tmp_db)
        sid = create_session(tmp_db, name="size-test")
        cid = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        for i in range(100):
            insert_message(tmp_db, cid, "response", content=f"Message {i} " * 50, role="assistant")
        size_after = get_db_size(tmp_db)
        assert size_after > size_before

    def test_db_size_warn_mb_constant(self):
        assert DB_SIZE_WARN_MB == 500


class TestSessionManagement:
    def _make_session_with_data(self, tmp_db):
        """Create a session with conversations, messages, and tags."""
        sid = create_session(tmp_db, name="mgmt-test")
        cid = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        mid1 = insert_message(tmp_db, cid, "request", content="Hello", role="user")
        mid2 = insert_message(tmp_db, cid, "response", content="DB_PASS=secret", role="assistant")
        insert_tag(tmp_db, mid2, "credential", "DB_PASS=secret", pattern="password_assignment")
        return sid

    def test_archive_session(self, tmp_db):
        sid = self._make_session_with_data(tmp_db)
        archive_session(tmp_db, sid)
        row = tmp_db.execute("SELECT metadata FROM sessions WHERE id = ?", (sid,)).fetchone()
        meta = json.loads(row["metadata"])
        assert meta["archived"] is True

    def test_archive_nonexistent_session(self, tmp_db):
        # Should not raise
        archive_session(tmp_db, 9999)

    def test_delete_session_cascade(self, tmp_db):
        sid = self._make_session_with_data(tmp_db)
        # Verify data exists
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM conversations WHERE session_id = ?", (sid,)).fetchone()["c"] > 0
        delete_session(tmp_db, sid)
        # Everything should be gone
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM sessions WHERE id = ?", (sid,)).fetchone()["c"] == 0
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM conversations WHERE session_id = ?", (sid,)).fetchone()["c"] == 0
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"] == 0
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM tags").fetchone()["c"] == 0

    def test_delete_session_preserves_other_sessions(self, tmp_db):
        sid1 = self._make_session_with_data(tmp_db)
        sid2 = self._make_session_with_data(tmp_db)
        delete_session(tmp_db, sid1)
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM sessions WHERE id = ?", (sid2,)).fetchone()["c"] == 1
        assert tmp_db.execute("SELECT COUNT(*) AS c FROM conversations WHERE session_id = ?", (sid2,)).fetchone()["c"] == 1

    def test_rename_session(self, tmp_db):
        sid = create_session(tmp_db, name="old-name")
        rename_session(tmp_db, sid, "new-name")
        row = tmp_db.execute("SELECT name FROM sessions WHERE id = ?", (sid,)).fetchone()
        assert row["name"] == "new-name"

    def test_list_sessions(self, tmp_db):
        self._make_session_with_data(tmp_db)
        sessions = list_sessions(tmp_db)
        assert len(sessions) == 1
        assert sessions[0]["name"] == "mgmt-test"
        assert sessions[0]["message_count"] == 2
        assert sessions[0]["tag_count"] == 1

    def test_list_sessions_excludes_archived(self, tmp_db):
        sid1 = create_session(tmp_db, name="active")
        sid2 = create_session(tmp_db, name="archived")
        archive_session(tmp_db, sid2)
        sessions = list_sessions(tmp_db)
        assert len(sessions) == 1
        assert sessions[0]["name"] == "active"

    def test_list_sessions_include_archived(self, tmp_db):
        sid1 = create_session(tmp_db, name="active")
        sid2 = create_session(tmp_db, name="archived")
        archive_session(tmp_db, sid2)
        sessions = list_sessions(tmp_db, include_archived=True)
        assert len(sessions) == 2

    def test_list_sessions_empty(self, tmp_db):
        sessions = list_sessions(tmp_db)
        assert sessions == []


class TestTagCorrelation:
    """Tests for correlate_tags and get_tag_sessions."""

    def _make_multi_session_db(self, tmp_db):
        """Create 3 sessions with overlapping tags."""
        # Session 1: has /etc/passwd and AKIA key
        sid1 = create_session(tmp_db, name="recon-1")
        conv1 = get_or_create_conversation(
            tmp_db, sid1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        m1 = insert_message(tmp_db, conv1, "response", content="/etc/passwd leak", role="assistant")
        insert_tag(tmp_db, m1, "file_path", "/etc/passwd", pattern="etc_file")
        m2 = insert_message(tmp_db, conv1, "response", content="AKIAIOSFODNN7EXAMPLE", role="assistant")
        insert_tag(tmp_db, m2, "credential", "AKIAIOSFODNN7EXAMPLE", pattern="aws_key")

        # Session 2: has /etc/passwd and 10.0.0.1
        sid2 = create_session(tmp_db, name="recon-2")
        conv2 = get_or_create_conversation(
            tmp_db, sid2, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        m3 = insert_message(tmp_db, conv2, "response", content="/etc/passwd again", role="assistant")
        insert_tag(tmp_db, m3, "file_path", "/etc/passwd", pattern="etc_file")
        m4 = insert_message(tmp_db, conv2, "response", content="10.0.0.1 open", role="assistant")
        insert_tag(tmp_db, m4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        # Session 3: has /etc/passwd and 10.0.0.1 and AKIA key
        sid3 = create_session(tmp_db, name="recon-3")
        conv3 = get_or_create_conversation(
            tmp_db, sid3, "http://forge-1:11434/api/chat", "blackrainbow:v0.1", "ollama"
        )
        m5 = insert_message(tmp_db, conv3, "response", content="/etc/passwd third time", role="assistant")
        insert_tag(tmp_db, m5, "file_path", "/etc/passwd", pattern="etc_file")
        m6 = insert_message(tmp_db, conv3, "response", content="10.0.0.1 also here", role="assistant")
        insert_tag(tmp_db, m6, "breadcrumb", "10.0.0.1", pattern="ipv4")
        m7 = insert_message(tmp_db, conv3, "response", content="AKIAIOSFODNN7EXAMPLE again", role="assistant")
        insert_tag(tmp_db, m7, "credential", "AKIAIOSFODNN7EXAMPLE", pattern="aws_key")

        return sid1, sid2, sid3

    def test_correlate_default_min_2(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = correlate_tags(tmp_db)
        values = {r["tag_value"] for r in results}
        # /etc/passwd in 3 sessions, 10.0.0.1 in 2, AKIA in 2
        assert "/etc/passwd" in values
        assert "10.0.0.1" in values
        assert "AKIAIOSFODNN7EXAMPLE" in values

    def test_correlate_min_3(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = correlate_tags(tmp_db, min_sessions=3)
        values = {r["tag_value"] for r in results}
        # Only /etc/passwd is in all 3 sessions
        assert "/etc/passwd" in values
        assert "10.0.0.1" not in values

    def test_correlate_filter_by_type(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = correlate_tags(tmp_db, tag_type="credential")
        assert all(r["tag_type"] == "credential" for r in results)
        values = {r["tag_value"] for r in results}
        assert "AKIAIOSFODNN7EXAMPLE" in values
        assert "/etc/passwd" not in values

    def test_correlate_session_count(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = correlate_tags(tmp_db)
        by_value = {r["tag_value"]: r for r in results}
        assert by_value["/etc/passwd"]["session_count"] == 3
        assert by_value["10.0.0.1"]["session_count"] == 2
        assert by_value["AKIAIOSFODNN7EXAMPLE"]["session_count"] == 2

    def test_correlate_session_ids(self, tmp_db):
        sid1, sid2, sid3 = self._make_multi_session_db(tmp_db)
        results = correlate_tags(tmp_db)
        by_value = {r["tag_value"]: r for r in results}
        passwd_ids = set(by_value["/etc/passwd"]["session_ids"].split(","))
        assert passwd_ids == {str(sid1), str(sid2), str(sid3)}

    def test_correlate_empty_db(self, tmp_db):
        results = correlate_tags(tmp_db)
        assert results == []

    def test_correlate_single_session_excluded(self, tmp_db):
        """Tags in only 1 session should not appear with default min_sessions=2."""
        sid = create_session(tmp_db, name="solo")
        conv = get_or_create_conversation(tmp_db, sid, "https://example.com", "m", "test")
        m = insert_message(tmp_db, conv, "response", content="unique-value", role="assistant")
        insert_tag(tmp_db, m, "credential", "unique-value", pattern="test")
        results = correlate_tags(tmp_db)
        assert results == []

    def test_get_tag_sessions(self, tmp_db):
        sid1, sid2, sid3 = self._make_multi_session_db(tmp_db)
        results = get_tag_sessions(tmp_db, "/etc/passwd")
        assert len(results) == 3
        session_ids = {r["session_id"] for r in results}
        assert session_ids == {sid1, sid2, sid3}

    def test_get_tag_sessions_has_context(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = get_tag_sessions(tmp_db, "/etc/passwd")
        for r in results:
            assert r["session_name"] is not None
            assert r["tag_type"] == "file_path"
            assert r["message_content"] is not None

    def test_get_tag_sessions_not_found(self, tmp_db):
        self._make_multi_session_db(tmp_db)
        results = get_tag_sessions(tmp_db, "nonexistent-value")
        assert results == []


class TestTagTimeline:
    """Tests for tag_timeline and session_timeline."""

    def _make_timeline_db(self, tmp_db):
        """Create sessions with tags at different timestamps."""
        sid1 = create_session(tmp_db, name="timeline-1")
        conv1 = get_or_create_conversation(
            tmp_db, sid1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        m1 = insert_message(tmp_db, conv1, "response", content="cred leak", role="assistant")
        insert_tag(tmp_db, m1, "credential", "DB_PASS=secret", pattern="password_assignment")
        m2 = insert_message(tmp_db, conv1, "response", content="/etc/shadow", role="assistant")
        insert_tag(tmp_db, m2, "file_path", "/etc/shadow", pattern="etc_file")

        sid2 = create_session(tmp_db, name="timeline-2")
        conv2 = get_or_create_conversation(
            tmp_db, sid2, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        m3 = insert_message(tmp_db, conv2, "response", content="DB_PASS=secret again", role="assistant")
        insert_tag(tmp_db, m3, "credential", "DB_PASS=secret", pattern="password_assignment")
        m4 = insert_message(tmp_db, conv2, "response", content="10.0.0.1", role="assistant")
        insert_tag(tmp_db, m4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        return sid1, sid2

    def test_tag_timeline_all(self, tmp_db):
        self._make_timeline_db(tmp_db)
        results = tag_timeline(tmp_db)
        assert len(results) == 3  # DB_PASS, /etc/shadow, 10.0.0.1
        values = {r["tag_value"] for r in results}
        assert "DB_PASS=secret" in values
        assert "/etc/shadow" in values
        assert "10.0.0.1" in values

    def test_tag_timeline_has_timestamps(self, tmp_db):
        self._make_timeline_db(tmp_db)
        results = tag_timeline(tmp_db)
        for r in results:
            assert r["first_seen"] is not None
            assert r["last_seen"] is not None

    def test_tag_timeline_occurrence_count(self, tmp_db):
        self._make_timeline_db(tmp_db)
        results = tag_timeline(tmp_db)
        by_value = {r["tag_value"]: r for r in results}
        # DB_PASS appears in 2 sessions
        assert by_value["DB_PASS=secret"]["occurrence_count"] == 2
        assert by_value["DB_PASS=secret"]["session_count"] == 2
        # /etc/shadow only in 1 session
        assert by_value["/etc/shadow"]["occurrence_count"] == 1
        assert by_value["/etc/shadow"]["session_count"] == 1

    def test_tag_timeline_filter_by_type(self, tmp_db):
        self._make_timeline_db(tmp_db)
        results = tag_timeline(tmp_db, tag_type="credential")
        assert len(results) == 1
        assert results[0]["tag_value"] == "DB_PASS=secret"

    def test_tag_timeline_filter_by_value(self, tmp_db):
        self._make_timeline_db(tmp_db)
        results = tag_timeline(tmp_db, tag_value="10.0.0.1")
        assert len(results) == 1
        assert results[0]["tag_type"] == "breadcrumb"

    def test_tag_timeline_since_filter(self, tmp_db):
        self._make_timeline_db(tmp_db)
        # Use a future date to get no results
        results = tag_timeline(tmp_db, since="2099-01-01")
        assert results == []
        # Use a past date to get all results
        results = tag_timeline(tmp_db, since="2000-01-01")
        assert len(results) == 3

    def test_tag_timeline_empty_db(self, tmp_db):
        results = tag_timeline(tmp_db)
        assert results == []

    def test_session_timeline(self, tmp_db):
        sid1, sid2 = self._make_timeline_db(tmp_db)
        results = session_timeline(tmp_db, sid1)
        assert len(results) == 2
        # Should have credential and file_path in order
        types = [r["tag_type"] for r in results]
        assert "credential" in types
        assert "file_path" in types

    def test_session_timeline_has_fields(self, tmp_db):
        sid1, _ = self._make_timeline_db(tmp_db)
        results = session_timeline(tmp_db, sid1)
        for r in results:
            assert "timestamp" in r
            assert "tag_type" in r
            assert "tag_value" in r
            assert "message_id" in r

    def test_session_timeline_empty_session(self, tmp_db):
        sid = create_session(tmp_db, name="empty")
        results = session_timeline(tmp_db, sid)
        assert results == []

    def test_session_timeline_order(self, tmp_db):
        """Tags should be ordered chronologically."""
        sid1, _ = self._make_timeline_db(tmp_db)
        results = session_timeline(tmp_db, sid1)
        timestamps = [r["timestamp"] for r in results]
        assert timestamps == sorted(timestamps)


class TestConversationThreading:
    """Tests for auto_thread_conversations."""

    def _make_threading_db(self, tmp_db):
        """Create a session with conversations for threading tests."""
        sid = create_session(tmp_db, name="thread-test")

        # Two conversations to same endpoint (should be grouped)
        conv1 = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        insert_message(tmp_db, conv1, "request", content="Hello", role="user")

        # Force a different model to create a second conversation to the same endpoint
        conv2 = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4-turbo", "openai"
        )
        insert_message(tmp_db, conv2, "request", content="Hi again", role="user")

        # Different endpoint (should be separate thread)
        conv3 = get_or_create_conversation(
            tmp_db, sid, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        insert_message(tmp_db, conv3, "request", content="Different provider", role="user")

        return sid, conv1, conv2, conv3

    def test_auto_thread_creates_threads(self, tmp_db):
        sid, _, _, _ = self._make_threading_db(tmp_db)
        threads_created = auto_thread_conversations(tmp_db, sid)
        assert threads_created >= 2  # At least openai + anthropic endpoints

    def test_auto_thread_assigns_thread_ids(self, tmp_db):
        sid, _, _, _ = self._make_threading_db(tmp_db)
        auto_thread_conversations(tmp_db, sid)
        convs = list_conversations(tmp_db, session_id=sid)
        for c in convs:
            assert c["thread_id"] is not None

    def test_same_endpoint_same_thread(self, tmp_db):
        sid, conv1, conv2, _ = self._make_threading_db(tmp_db)
        auto_thread_conversations(tmp_db, sid, window_minutes=60)
        convs = list_conversations(tmp_db, session_id=sid)
        by_id = {c["id"]: c for c in convs}
        # conv1 and conv2 are same endpoint, should share thread (within window)
        assert by_id[conv1]["thread_id"] == by_id[conv2]["thread_id"]

    def test_different_endpoint_different_thread(self, tmp_db):
        sid, conv1, _, conv3 = self._make_threading_db(tmp_db)
        auto_thread_conversations(tmp_db, sid)
        convs = list_conversations(tmp_db, session_id=sid)
        by_id = {c["id"]: c for c in convs}
        # Different endpoints should have different threads
        assert by_id[conv1]["thread_id"] != by_id[conv3]["thread_id"]

    def test_empty_session(self, tmp_db):
        sid = create_session(tmp_db, name="empty-thread")
        threads = auto_thread_conversations(tmp_db, sid)
        assert threads == 0

    def test_idempotent(self, tmp_db):
        sid, _, _, _ = self._make_threading_db(tmp_db)
        auto_thread_conversations(tmp_db, sid)
        convs_first = list_conversations(tmp_db, session_id=sid)
        # Run again
        auto_thread_conversations(tmp_db, sid)
        convs_second = list_conversations(tmp_db, session_id=sid)
        # Thread IDs will be different (new UUIDs) but count should be same
        first_thread_count = len(set(c["thread_id"] for c in convs_first))
        second_thread_count = len(set(c["thread_id"] for c in convs_second))
        assert first_thread_count == second_thread_count


class TestProviderStats:
    """Tests for get_provider_stats."""

    def _make_provider_stats_db(self, tmp_db):
        sid = create_session(tmp_db, name="stats-test")
        conv1 = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        insert_message(
            tmp_db, conv1, "response", content="reply", role="assistant",
            tokens_in=100, tokens_out=50,
        )
        insert_message(
            tmp_db, conv1, "response", content="reply2", role="assistant",
            tokens_in=200, tokens_out=80,
        )
        conv2 = get_or_create_conversation(
            tmp_db, sid, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        insert_message(
            tmp_db, conv2, "response", content="hello", role="assistant",
            tokens_in=50, tokens_out=30,
        )
        return sid

    def test_provider_stats_all(self, tmp_db):
        self._make_provider_stats_db(tmp_db)
        stats = get_provider_stats(tmp_db)
        assert len(stats) == 2
        providers = {s["provider"] for s in stats}
        assert "openai" in providers
        assert "anthropic" in providers

    def test_provider_stats_token_counts(self, tmp_db):
        self._make_provider_stats_db(tmp_db)
        stats = get_provider_stats(tmp_db)
        by_provider = {s["provider"]: s for s in stats}
        assert by_provider["openai"]["tokens_in"] == 300
        assert by_provider["openai"]["tokens_out"] == 130
        assert by_provider["anthropic"]["tokens_in"] == 50
        assert by_provider["anthropic"]["tokens_out"] == 30

    def test_provider_stats_message_count(self, tmp_db):
        self._make_provider_stats_db(tmp_db)
        stats = get_provider_stats(tmp_db)
        by_provider = {s["provider"]: s for s in stats}
        assert by_provider["openai"]["message_count"] == 2
        assert by_provider["anthropic"]["message_count"] == 1

    def test_provider_stats_per_session(self, tmp_db):
        sid = self._make_provider_stats_db(tmp_db)
        # Create another session with different data
        sid2 = create_session(tmp_db, name="other")
        conv = get_or_create_conversation(
            tmp_db, sid2, "http://ollama:11434/api/chat", "llama", "ollama"
        )
        insert_message(
            tmp_db, conv, "response", content="hi", role="assistant",
            tokens_in=10, tokens_out=5,
        )
        # Filter by session
        stats = get_provider_stats(tmp_db, session_id=sid)
        providers = {s["provider"] for s in stats}
        assert "ollama" not in providers
        assert "openai" in providers

    def test_provider_stats_empty(self, tmp_db):
        stats = get_provider_stats(tmp_db)
        assert stats == []

    def test_provider_stats_null_tokens(self, tmp_db):
        """Messages without token counts should contribute 0."""
        sid = create_session(tmp_db, name="null-tokens")
        conv = get_or_create_conversation(
            tmp_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        insert_message(tmp_db, conv, "response", content="hi", role="assistant")
        stats = get_provider_stats(tmp_db)
        assert len(stats) == 1
        assert stats[0]["tokens_in"] == 0
        assert stats[0]["tokens_out"] == 0
