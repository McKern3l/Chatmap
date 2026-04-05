"""SQLite storage layer with FTS5 full-text search."""

import json
import os
import sqlite3
import uuid
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT,
    started_at  TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at    TEXT,
    metadata    TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS conversations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES sessions(id),
    endpoint        TEXT NOT NULL,
    model           TEXT,
    provider        TEXT DEFAULT 'unknown',
    started_at      TEXT NOT NULL DEFAULT (datetime('now')),
    message_count   INTEGER DEFAULT 0,
    summary         TEXT,
    thread_id       TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    direction       TEXT NOT NULL CHECK (direction IN ('request', 'response')),
    timestamp       TEXT NOT NULL DEFAULT (datetime('now')),
    method          TEXT,
    url             TEXT,
    status_code     INTEGER,
    headers         TEXT DEFAULT '{}',
    body_raw        TEXT,
    body_parsed     TEXT DEFAULT '{}',
    role            TEXT,
    content         TEXT,
    model           TEXT,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    duration_ms     INTEGER
);

CREATE TABLE IF NOT EXISTS tags (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL REFERENCES messages(id),
    tag_type    TEXT NOT NULL,
    tag_value   TEXT NOT NULL,
    pattern     TEXT,
    context     TEXT,
    confidence  REAL DEFAULT 1.0
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    body_raw,
    content='messages',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content, body_raw)
    VALUES (new.id, new.content, new.body_raw);
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, body_raw)
    VALUES ('delete', old.id, old.content, old.body_raw);
END;

CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, body_raw)
    VALUES ('delete', old.id, old.content, old.body_raw);
    INSERT INTO messages_fts(rowid, content, body_raw)
    VALUES (new.id, new.content, new.body_raw);
END;

CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id);
CREATE INDEX IF NOT EXISTS idx_conversations_provider ON conversations(provider);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_direction ON messages(direction);
CREATE INDEX IF NOT EXISTS idx_tags_message ON tags(message_id);
CREATE INDEX IF NOT EXISTS idx_tags_type ON tags(tag_type);
"""

DEFAULT_DB_DIR = Path.home() / ".chatmap"
DEFAULT_DB_PATH = DEFAULT_DB_DIR / "chatmap.db"


def get_db(db_path: str | None = None) -> sqlite3.Connection:
    """Open or create a database connection with restrictive permissions."""
    path = Path(db_path) if db_path else DEFAULT_DB_PATH
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    # Restrict DB file to owner-only (contains intercepted credentials/traffic)
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _ensure_thread_id_column(conn: sqlite3.Connection) -> None:
    """Add thread_id column to conversations if it doesn't exist (migration)."""
    cols = conn.execute("PRAGMA table_info(conversations)").fetchall()
    col_names = {c["name"] for c in cols}
    if "thread_id" not in col_names:
        conn.execute("ALTER TABLE conversations ADD COLUMN thread_id TEXT")
        conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    """Initialize schema and FTS5 tables."""
    conn.executescript(_SCHEMA)
    conn.commit()
    _ensure_thread_id_column(conn)


def create_session(conn: sqlite3.Connection, name: str | None = None) -> int:
    """Create a new capture session. Returns session ID."""
    cur = conn.execute("INSERT INTO sessions (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def end_session(conn: sqlite3.Connection, session_id: int) -> None:
    """Mark a session as ended."""
    conn.execute(
        "UPDATE sessions SET ended_at = datetime('now') WHERE id = ?", (session_id,)
    )
    conn.commit()


def get_or_create_conversation(
    conn: sqlite3.Connection,
    session_id: int,
    endpoint: str,
    model: str | None,
    provider: str,
) -> int:
    """Find existing conversation or create new one. Returns conversation ID."""
    row = conn.execute(
        """SELECT id FROM conversations
           WHERE session_id = ? AND endpoint = ? AND model IS ?
           ORDER BY started_at DESC LIMIT 1""",
        (session_id, endpoint, model),
    ).fetchone()

    if row:
        return row["id"]

    cur = conn.execute(
        "INSERT INTO conversations (session_id, endpoint, model, provider) VALUES (?, ?, ?, ?)",
        (session_id, endpoint, model, provider),
    )
    conn.commit()
    return cur.lastrowid


def insert_message(
    conn: sqlite3.Connection,
    conversation_id: int,
    direction: str,
    *,
    method: str | None = None,
    url: str | None = None,
    status_code: int | None = None,
    headers: dict | None = None,
    body_raw: str | None = None,
    body_parsed: dict | None = None,
    role: str | None = None,
    content: str | None = None,
    model: str | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    duration_ms: int | None = None,
) -> int:
    """Insert a message and update conversation count. Returns message ID."""
    cur = conn.execute(
        """INSERT INTO messages
           (conversation_id, direction, method, url, status_code,
            headers, body_raw, body_parsed, role, content,
            model, tokens_in, tokens_out, duration_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            conversation_id,
            direction,
            method,
            url,
            status_code,
            json.dumps(headers or {}),
            body_raw,
            json.dumps(body_parsed or {}),
            role,
            content,
            model,
            tokens_in,
            tokens_out,
            duration_ms,
        ),
    )
    conn.execute(
        "UPDATE conversations SET message_count = message_count + 1 WHERE id = ?",
        (conversation_id,),
    )
    conn.commit()
    return cur.lastrowid


def insert_tag(
    conn: sqlite3.Connection,
    message_id: int,
    tag_type: str,
    tag_value: str,
    *,
    pattern: str | None = None,
    context: str | None = None,
    confidence: float = 1.0,
) -> int:
    """Insert a tag. Returns tag ID."""
    cur = conn.execute(
        "INSERT INTO tags (message_id, tag_type, tag_value, pattern, context, confidence) VALUES (?, ?, ?, ?, ?, ?)",
        (message_id, tag_type, tag_value, pattern, context, confidence),
    )
    conn.commit()
    return cur.lastrowid


def search_messages(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int = 50,
    tag_type: str | None = None,
    provider: str | None = None,
) -> list[dict]:
    """Full-text search across message content. Returns matching messages with context."""
    sql = """
        SELECT m.id, m.conversation_id, m.direction, m.role, m.content,
               m.timestamp, c.endpoint, c.model, c.provider,
               highlight(messages_fts, 0, '>>>', '<<<') AS highlight
        FROM messages_fts
        JOIN messages m ON m.id = messages_fts.rowid
        JOIN conversations c ON c.id = m.conversation_id
        WHERE messages_fts MATCH ?
    """
    params: list = [query]

    if tag_type:
        sql += " AND m.id IN (SELECT message_id FROM tags WHERE tag_type = ?)"
        params.append(tag_type)
    if provider:
        sql += " AND c.provider = ?"
        params.append(provider)

    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in rows]


def list_conversations(
    conn: sqlite3.Connection,
    *,
    session_id: int | None = None,
    provider: str | None = None,
) -> list[dict]:
    """List conversations with tag counts."""
    sql = """
        SELECT c.*,
               (SELECT COUNT(*) FROM tags t
                JOIN messages m ON m.id = t.message_id
                WHERE m.conversation_id = c.id) AS tag_count
        FROM conversations c
        WHERE 1=1
    """
    params: list = []

    if session_id is not None:
        sql += " AND c.session_id = ?"
        params.append(session_id)
    if provider:
        sql += " AND c.provider = ?"
        params.append(provider)

    sql += " ORDER BY c.started_at DESC"
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_conversation_messages(
    conn: sqlite3.Connection, conversation_id: int
) -> list[dict]:
    """Get all messages in a conversation with their tags."""
    messages = conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY timestamp",
        (conversation_id,),
    ).fetchall()

    result = []
    for msg in messages:
        m = dict(msg)
        tags = conn.execute(
            "SELECT * FROM tags WHERE message_id = ?", (m["id"],)
        ).fetchall()
        m["tags"] = [dict(t) for t in tags]
        result.append(m)

    return result


def get_tags(
    conn: sqlite3.Connection,
    *,
    tag_type: str | None = None,
    conversation_id: int | None = None,
) -> list[dict]:
    """List tags with message and conversation context."""
    sql = """
        SELECT t.*, m.conversation_id, m.direction, m.role,
               c.endpoint, c.model, c.provider
        FROM tags t
        JOIN messages m ON m.id = t.message_id
        JOIN conversations c ON c.id = m.conversation_id
        WHERE 1=1
    """
    params: list = []

    if tag_type:
        sql += " AND t.tag_type = ?"
        params.append(tag_type)
    if conversation_id is not None:
        sql += " AND m.conversation_id = ?"
        params.append(conversation_id)

    sql += " ORDER BY t.id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_session_tags(conn: sqlite3.Connection, session_id: int) -> dict[str, int]:
    """Return tag counts grouped by type for a session."""
    rows = conn.execute(
        """SELECT t.tag_type, COUNT(*) AS c
           FROM tags t
           JOIN messages m ON m.id = t.message_id
           JOIN conversations cv ON cv.id = m.conversation_id
           WHERE cv.session_id = ?
           GROUP BY t.tag_type
           ORDER BY c DESC""",
        (session_id,),
    ).fetchall()
    return {r["tag_type"]: r["c"] for r in rows}


def diff_sessions(
    conn: sqlite3.Connection, session_id_a: int, session_id_b: int
) -> dict:
    """Compare tag profiles between two sessions.

    Returns dict with:
        tags_only_a: set of tag types only in session A
        tags_only_b: set of tag types only in session B
        tags_both: set of tag types in both sessions
        count_diff_by_type: dict mapping tag_type -> (count_a, count_b)
    """
    tags_a = get_session_tags(conn, session_id_a)
    tags_b = get_session_tags(conn, session_id_b)

    types_a = set(tags_a.keys())
    types_b = set(tags_b.keys())

    all_types = types_a | types_b
    count_diff = {}
    for t in sorted(all_types):
        count_diff[t] = (tags_a.get(t, 0), tags_b.get(t, 0))

    return {
        "tags_only_a": types_a - types_b,
        "tags_only_b": types_b - types_a,
        "tags_both": types_a & types_b,
        "count_diff_by_type": count_diff,
    }


def archive_session(conn: sqlite3.Connection, session_id: int) -> None:
    """Mark a session as archived via its metadata JSON."""
    row = conn.execute(
        "SELECT metadata FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if row is None:
        return
    meta = json.loads(row["metadata"] or "{}")
    meta["archived"] = True
    conn.execute(
        "UPDATE sessions SET metadata = ? WHERE id = ?",
        (json.dumps(meta), session_id),
    )
    conn.commit()


def delete_session(conn: sqlite3.Connection, session_id: int) -> None:
    """CASCADE delete a session: tags → messages → conversations → session."""
    # Delete tags via messages via conversations
    conn.execute(
        """DELETE FROM tags WHERE message_id IN (
               SELECT m.id FROM messages m
               JOIN conversations c ON c.id = m.conversation_id
               WHERE c.session_id = ?)""",
        (session_id,),
    )
    # Delete messages via conversations
    conn.execute(
        """DELETE FROM messages WHERE conversation_id IN (
               SELECT id FROM conversations WHERE session_id = ?)""",
        (session_id,),
    )
    # Delete conversations
    conn.execute("DELETE FROM conversations WHERE session_id = ?", (session_id,))
    # Delete session
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()


def rename_session(conn: sqlite3.Connection, session_id: int, new_name: str) -> None:
    """Rename a session."""
    conn.execute(
        "UPDATE sessions SET name = ? WHERE id = ?", (new_name, session_id)
    )
    conn.commit()


def list_sessions(
    conn: sqlite3.Connection, include_archived: bool = False
) -> list[dict]:
    """Return all sessions with message and tag counts."""
    sql = """
        SELECT s.*,
               (SELECT COUNT(*) FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.session_id = s.id) AS message_count,
               (SELECT COUNT(*) FROM tags t
                JOIN messages m ON m.id = t.message_id
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.session_id = s.id) AS tag_count
        FROM sessions s
    """
    if not include_archived:
        sql += " WHERE json_extract(s.metadata, '$.archived') IS NOT 1"
    sql += " ORDER BY s.started_at DESC"
    rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def correlate_tags(
    conn: sqlite3.Connection,
    min_sessions: int = 2,
    tag_type: str | None = None,
) -> list[dict]:
    """Find tag values appearing across multiple sessions.

    Returns rows with: tag_value, tag_type, pattern, session_count, session_ids.
    """
    sql = """
        SELECT t.tag_value, t.tag_type, t.pattern,
               COUNT(DISTINCT c.session_id) AS session_count,
               GROUP_CONCAT(DISTINCT c.session_id) AS session_ids
        FROM tags t
        JOIN messages m ON m.id = t.message_id
        JOIN conversations c ON c.id = m.conversation_id
        WHERE 1=1
    """
    params: list = []

    if tag_type:
        sql += " AND t.tag_type = ?"
        params.append(tag_type)

    sql += " GROUP BY t.tag_value, t.tag_type, t.pattern"
    sql += " HAVING COUNT(DISTINCT c.session_id) >= ?"
    params.append(min_sessions)
    sql += " ORDER BY session_count DESC, t.tag_value"

    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_tag_sessions(conn: sqlite3.Connection, tag_value: str) -> list[dict]:
    """Return all sessions where a specific tag value was found, with context."""
    sql = """
        SELECT DISTINCT s.id AS session_id, s.name AS session_name,
               s.started_at, t.tag_type, t.pattern, t.context,
               m.content AS message_content, m.timestamp AS message_timestamp
        FROM tags t
        JOIN messages m ON m.id = t.message_id
        JOIN conversations c ON c.id = m.conversation_id
        JOIN sessions s ON s.id = c.session_id
        WHERE t.tag_value = ?
        ORDER BY s.started_at, m.timestamp
    """
    rows = conn.execute(sql, (tag_value,)).fetchall()
    return [dict(r) for r in rows]


def tag_timeline(
    conn: sqlite3.Connection,
    tag_type: str | None = None,
    tag_value: str | None = None,
    since: str | None = None,
) -> list[dict]:
    """Return tags with first_seen, last_seen, occurrence_count, session_count.

    Ordered by first_seen.
    """
    sql = """
        SELECT t.tag_value, t.tag_type,
               MIN(m.timestamp) AS first_seen,
               MAX(m.timestamp) AS last_seen,
               COUNT(*) AS occurrence_count,
               COUNT(DISTINCT c.session_id) AS session_count
        FROM tags t
        JOIN messages m ON m.id = t.message_id
        JOIN conversations c ON c.id = m.conversation_id
        WHERE 1=1
    """
    params: list = []

    if tag_type:
        sql += " AND t.tag_type = ?"
        params.append(tag_type)
    if tag_value:
        sql += " AND t.tag_value = ?"
        params.append(tag_value)
    if since:
        sql += " AND m.timestamp >= ?"
        params.append(since)

    sql += " GROUP BY t.tag_value, t.tag_type"
    sql += " ORDER BY first_seen"

    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def session_timeline(conn: sqlite3.Connection, session_id: int) -> list[dict]:
    """Chronological tag detections within one session.

    Returns: timestamp, tag_type, tag_value, message_id.
    """
    sql = """
        SELECT m.timestamp, t.tag_type, t.tag_value, t.message_id
        FROM tags t
        JOIN messages m ON m.id = t.message_id
        JOIN conversations c ON c.id = m.conversation_id
        WHERE c.session_id = ?
        ORDER BY m.timestamp, t.id
    """
    rows = conn.execute(sql, (session_id,)).fetchall()
    return [dict(r) for r in rows]


DB_SIZE_WARN_MB = 500


def get_db_size(conn: sqlite3.Connection) -> int:
    """Return database file size in bytes via PRAGMA page_count * page_size."""
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    return page_count * page_size


def get_stats(conn: sqlite3.Connection) -> dict:
    """Summary statistics for the database."""
    stats = {}
    for table in ["sessions", "conversations", "messages", "tags"]:
        row = conn.execute(f"SELECT COUNT(*) as c FROM {table}").fetchone()  # noqa: S608
        stats[table] = row["c"]

    # Tag breakdown
    rows = conn.execute(
        "SELECT tag_type, COUNT(*) as c FROM tags GROUP BY tag_type ORDER BY c DESC"
    ).fetchall()
    stats["tags_by_type"] = {r["tag_type"]: r["c"] for r in rows}

    # Provider breakdown
    rows = conn.execute(
        "SELECT provider, COUNT(*) as c FROM conversations GROUP BY provider ORDER BY c DESC"
    ).fetchall()
    stats["conversations_by_provider"] = {r["provider"]: r["c"] for r in rows}

    return stats


def auto_thread_conversations(
    conn: sqlite3.Connection, session_id: int, window_minutes: int = 5
) -> int:
    """Group conversations to the same endpoint within a time window under one thread_id.

    Returns the number of threads created.
    """
    _ensure_thread_id_column(conn)
    rows = conn.execute(
        """SELECT id, endpoint, started_at FROM conversations
           WHERE session_id = ?
           ORDER BY endpoint, started_at""",
        (session_id,),
    ).fetchall()

    threads_created = 0
    prev_endpoint = None
    prev_time = None
    current_thread = None

    from datetime import datetime, timedelta

    for row in rows:
        endpoint = row["endpoint"]
        started = datetime.fromisoformat(row["started_at"])

        if (
            endpoint != prev_endpoint
            or prev_time is None
            or (started - prev_time) > timedelta(minutes=window_minutes)
        ):
            current_thread = str(uuid.uuid4())
            threads_created += 1

        conn.execute(
            "UPDATE conversations SET thread_id = ? WHERE id = ?",
            (current_thread, row["id"]),
        )
        prev_endpoint = endpoint
        prev_time = started

    conn.commit()
    return threads_created


def get_provider_stats(
    conn: sqlite3.Connection, session_id: int | None = None
) -> list[dict]:
    """Aggregate tokens_in/tokens_out by provider and model.

    Returns list of dicts with: provider, model, tokens_in, tokens_out, message_count.
    """
    sql = """
        SELECT c.provider, c.model,
               COALESCE(SUM(m.tokens_in), 0) AS tokens_in,
               COALESCE(SUM(m.tokens_out), 0) AS tokens_out,
               COUNT(m.id) AS message_count
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id
        WHERE 1=1
    """
    params: list = []

    if session_id is not None:
        sql += " AND c.session_id = ?"
        params.append(session_id)

    sql += " GROUP BY c.provider, c.model ORDER BY tokens_in DESC"
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]
