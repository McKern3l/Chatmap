"""Performance tests for chatmap — insert 10k messages, time core operations."""

import sqlite3
import time

import pytest

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    get_stats,
    get_tags,
    init_db,
    insert_message,
    insert_tag,
    search_messages,
)
from chatmap.exporter import export_csv


@pytest.fixture
def large_db(tmp_path):
    """Database with 10,000 messages and tags for performance testing."""
    db_path = str(tmp_path / "perf.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    init_db(conn)

    session_id = create_session(conn, name="perf-session")

    tag_types = ["credential", "file_path", "breadcrumb", "error", "sensitive"]
    tag_values = [
        ("credential", "DB_PASSWORD=secret123", "password_assignment"),
        ("file_path", "/etc/passwd", "etc_file"),
        ("breadcrumb", "192.168.1.50", "ipv4"),
        ("error", "Traceback (most recent call last)", "python_traceback"),
        ("sensitive", "admin@corp.internal.com", "email"),
    ]

    # Create 100 conversations with 100 messages each = 10,000 messages
    for i in range(100):
        conv_id = get_or_create_conversation(
            conn,
            session_id,
            f"https://api.example.com/v{i % 5}/chat",
            f"model-{i % 3}",
            ["openai", "anthropic", "ollama"][i % 3],
        )
        for j in range(100):
            msg_id = insert_message(
                conn,
                conv_id,
                "response" if j % 2 else "request",
                content=f"Message {i}-{j}: The server at 192.168.1.{j} returned /etc/passwd with DB_PASSWORD=secret{j}",
                role="assistant" if j % 2 else "user",
            )
            # Add a tag to every 5th message
            if j % 5 == 0:
                tt, tv, tp = tag_values[j % len(tag_values)]
                insert_tag(conn, msg_id, tt, tv, pattern=tp)

    conn.commit()
    yield conn
    conn.close()


@pytest.mark.slow
class TestPerformance:
    def test_search_messages_under_5s(self, large_db):
        start = time.monotonic()
        results = search_messages(large_db, "passwd", limit=50)
        elapsed = time.monotonic() - start
        assert elapsed < 5.0, f"search_messages took {elapsed:.2f}s"
        assert len(results) > 0

    def test_get_tags_under_5s(self, large_db):
        start = time.monotonic()
        tags = get_tags(large_db)
        elapsed = time.monotonic() - start
        assert elapsed < 5.0, f"get_tags took {elapsed:.2f}s"
        assert len(tags) > 0

    def test_get_stats_under_5s(self, large_db):
        start = time.monotonic()
        stats = get_stats(large_db)
        elapsed = time.monotonic() - start
        assert elapsed < 5.0, f"get_stats took {elapsed:.2f}s"
        assert stats["messages"] == 10000

    def test_export_csv_under_5s(self, large_db):
        # Get all conversation IDs
        rows = large_db.execute("SELECT id FROM conversations").fetchall()
        conv_ids = [r["id"] for r in rows]
        start = time.monotonic()
        result = export_csv(large_db, conv_ids)
        elapsed = time.monotonic() - start
        assert elapsed < 5.0, f"export_csv took {elapsed:.2f}s"
        assert len(result) > 0
