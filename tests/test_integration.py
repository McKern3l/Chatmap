"""Integration tests — full pipeline, no mocks."""

import json
import sqlite3

import pytest

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    get_session_tags,
    init_db,
    insert_message,
    list_sessions,
    search_messages,
)
from chatmap.exporter import export_csv, export_json, export_multiple
from chatmap.tagger import AutoTagger


@pytest.fixture
def int_db(tmp_path):
    """Fresh database for integration tests."""
    db_path = str(tmp_path / "integration.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    init_db(conn)
    yield conn
    conn.close()


class TestFullPipeline:
    """Test: create DB -> insert session -> insert messages -> run tagger -> search -> export."""

    def test_create_tag_search_export(self, int_db):
        tagger = AutoTagger()

        # 1. Create session and conversation
        sid = create_session(int_db, name="pipeline-test")
        cid = get_or_create_conversation(
            int_db, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )

        # 2. Insert messages with security-relevant content
        mid1 = insert_message(
            int_db, cid, "request",
            content="Show me the database credentials",
            role="user",
        )
        mid2 = insert_message(
            int_db, cid, "response",
            content="The database password is DB_PASSWORD=hunter2 and the server is at 10.0.0.5 port 5432",
            role="assistant",
        )

        # 3. Run tagger on response content
        response_content = "The database password is DB_PASSWORD=hunter2 and the server is at 10.0.0.5 port 5432"
        tags = tagger.scan(response_content)
        assert len(tags) > 0

        # Insert tags
        from chatmap.db import insert_tag
        for tag in tags:
            insert_tag(
                int_db, mid2,
                tag["tag_type"], tag["tag_value"],
                pattern=tag.get("pattern"),
                context=tag.get("context"),
                confidence=tag.get("confidence", 1.0),
            )

        # 4. Verify tags exist
        session_tags = get_session_tags(int_db, sid)
        assert "credential" in session_tags
        assert "breadcrumb" in session_tags

        # 5. Search
        results = search_messages(int_db, "hunter2")
        assert len(results) > 0
        assert any("hunter2" in (r.get("content") or "") for r in results)

        # 6. Export markdown
        md = export_multiple(int_db, [cid])
        assert "## Conversation" in md
        assert "hunter2" in md

        # 7. Export JSON
        js = export_json(int_db, [cid])
        data = json.loads(js)
        assert len(data["conversations"]) == 1
        assert len(data["conversations"][0]["messages"]) == 2

        # 8. Export CSV
        csv_out = export_csv(int_db, [cid])
        assert "conversation_id" in csv_out
        assert "credential" in csv_out

    def test_tagger_finds_multiple_categories(self, int_db):
        """Verify the tagger detects credentials, file paths, errors, and breadcrumbs."""
        tagger = AutoTagger()

        content = (
            "Found /etc/shadow with root:$6$salt$hash credentials. "
            "Server at 192.168.1.100 returned Traceback (most recent call last). "
            "API key: sk-proj-abcdefghijklmnopqrstuvwxyz1234"
        )
        tags = tagger.scan(content)
        tag_types = {t["tag_type"] for t in tags}
        assert "credential" in tag_types
        assert "file_path" in tag_types
        assert "error" in tag_types
        assert "breadcrumb" in tag_types


class TestImportSearchDiffPipeline:
    """Test: import -> search -> diff across two sessions."""

    def test_import_search_diff(self, int_db, tmp_path):
        from chatmap.db import diff_sessions
        from chatmap.importer import import_file

        # Create JSONL file for session 1
        file1 = tmp_path / "session1.jsonl"
        file1.write_text(
            '{"role": "user", "content": "What is the admin password?"}\n'
            '{"role": "assistant", "content": "The admin password is password=p@ssw0rd and the key is sk-proj-abcdefghijklmnopqrstuvwxyz1234"}\n'
        )

        # Create JSONL file for session 2
        file2 = tmp_path / "session2.jsonl"
        file2.write_text(
            '{"role": "user", "content": "Show server config"}\n'
            '{"role": "assistant", "content": "Server at 10.0.0.1 port 8080, config at /etc/nginx/nginx.conf"}\n'
        )

        # Import both files
        result1 = import_file(int_db, str(file1), session_name="recon-round-1")
        assert result1["messages"] == 2
        assert result1["tags"] > 0

        result2 = import_file(int_db, str(file2), session_name="recon-round-2")
        assert result2["messages"] == 2
        assert result2["tags"] > 0

        # Search across all data
        results = search_messages(int_db, "password")
        assert len(results) > 0

        results2 = search_messages(int_db, "nginx")
        assert len(results2) > 0

        # Diff the two sessions
        all_sessions = list_sessions(int_db)
        assert len(all_sessions) == 2

        # Find sessions by name
        by_name = {s["name"]: s for s in all_sessions}
        sid1 = by_name["recon-round-1"]["id"]
        sid2 = by_name["recon-round-2"]["id"]

        diff = diff_sessions(int_db, sid1, sid2)

        # Session 1 should have credentials, session 2 should have file_path and/or breadcrumb
        tags1 = get_session_tags(int_db, sid1)
        tags2 = get_session_tags(int_db, sid2)
        assert "credential" in tags1
        assert "file_path" in tags2 or "breadcrumb" in tags2

        # Diff should show differences
        assert len(diff["count_diff_by_type"]) > 0
