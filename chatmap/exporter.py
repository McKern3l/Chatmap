"""Markdown evidence exporter for security assessment reports."""

from __future__ import annotations

import csv
import io
import json
import sqlite3

from chatmap.db import get_conversation_messages, get_tags, list_conversations

ExportFormat = str  # "markdown", "json", "csv"


def _get_conversation_meta(conn: sqlite3.Connection, conversation_id: int) -> dict | None:
    """Fetch conversation metadata."""
    row = conn.execute(
        """SELECT c.*, s.name AS session_name
           FROM conversations c
           JOIN sessions s ON s.id = c.session_id
           WHERE c.id = ?""",
        (conversation_id,),
    ).fetchone()
    return dict(row) if row else None


def _annotate_content(content: str, tags: list[dict]) -> str:
    """Annotate message content with inline tag markers.

    Inserts ← [tag_type: pattern] markers after each tagged value found in the content.
    Works right-to-left so insertion offsets stay valid.
    """
    if not tags or not content:
        return content or ""

    # Build a list of (position, marker) for each tag value found in the content.
    insertions: list[tuple[int, str]] = []
    for tag in tags:
        value = tag.get("tag_value", "")
        pattern = tag.get("pattern", "")
        tag_type = tag.get("tag_type", "")
        if not value:
            continue
        idx = content.find(value)
        if idx == -1:
            continue
        end = idx + len(value)
        marker = f"  \u2190 [{tag_type}: {pattern}]" if pattern else f"  \u2190 [{tag_type}]"
        insertions.append((end, marker))

    # Sort by position descending so we can insert without shifting earlier offsets.
    insertions.sort(key=lambda x: x[0], reverse=True)

    # Deduplicate positions (only one marker per position).
    seen_positions: set[int] = set()
    for pos, marker in insertions:
        if pos in seen_positions:
            continue
        seen_positions.add(pos)
        # Find the end of the line for this position to place marker there.
        line_end = content.find("\n", pos)
        insert_at = line_end if line_end != -1 else len(content)
        content = content[:insert_at] + marker + content[insert_at:]

    return content


def export_conversation(
    conn: sqlite3.Connection,
    conversation_id: int,
    tag_filter: str | None = None,
) -> str:
    """Generate a markdown evidence block for a conversation.

    Args:
        conn: Database connection.
        conversation_id: ID of the conversation to export.
        tag_filter: If set, only include messages that have tags of this type.

    Returns:
        Formatted markdown string.
    """
    meta = _get_conversation_meta(conn, conversation_id)
    if meta is None:
        return f"## Conversation #{conversation_id} \u2014 not found\n"

    messages = get_conversation_messages(conn, conversation_id)

    # Gather all tags for this conversation for the summary section.
    all_tags = get_tags(conn, conversation_id=conversation_id)

    # Apply tag filter: only keep messages that have at least one tag of the given type.
    if tag_filter:
        filtered_messages = []
        for msg in messages:
            msg_tags = msg.get("tags", [])
            if any(t["tag_type"] == tag_filter for t in msg_tags):
                filtered_messages.append(msg)
        messages = filtered_messages
        all_tags = [t for t in all_tags if t["tag_type"] == tag_filter]

    # Build header.
    lines: list[str] = []
    endpoint = meta.get("endpoint", "unknown")
    session_name = meta.get("session_name") or "unnamed"
    provider = meta.get("provider", "unknown")
    model = meta.get("model", "unknown")
    started = meta.get("started_at", "unknown")
    msg_count = meta.get("message_count", 0)

    lines.append(f"## Conversation #{conversation_id} \u2014 {endpoint}")
    lines.append(f"**Session:** {session_name}")
    lines.append(f"**Provider:** {provider} | **Model:** {model}")
    lines.append(f"**Started:** {started}")
    lines.append(f"**Messages:** {msg_count}")
    lines.append("")

    # Tags summary.
    if all_tags:
        lines.append("### Tags Detected")
        for tag in all_tags:
            tag_type = tag.get("tag_type", "")
            tag_value = tag.get("tag_value", "")
            pattern = tag.get("pattern", "")
            direction = tag.get("direction", "")
            msg_id = tag.get("message_id", "")
            pattern_part = f" ({pattern})" if pattern else ""
            lines.append(f"- **{tag_type}** `{tag_value}`{pattern_part} in {direction} #{msg_id}")
        lines.append("")

    lines.append("---")
    lines.append("")

    # Messages.
    for i, msg in enumerate(messages, 1):
        direction = msg.get("direction", "unknown").upper()
        role = msg.get("role", "unknown")
        content = msg.get("content", "") or ""
        msg_tags = msg.get("tags", [])

        lines.append(f"### Message {i} \u2014 {direction} ({role})")
        annotated = _annotate_content(content, msg_tags)
        # Use 4-backtick fence to prevent breakout from LLM responses containing ```
        lines.append("````")
        lines.append(annotated)
        lines.append("````")
        lines.append("")

    return "\n".join(lines)


def export_multiple(
    conn: sqlite3.Connection,
    conversation_ids: list[int],
    tag_filter: str | None = None,
) -> str:
    """Export multiple conversations as a single markdown document.

    Args:
        conn: Database connection.
        conversation_ids: List of conversation IDs to export.
        tag_filter: If set, only include messages that have tags of this type.

    Returns:
        Combined markdown string with all conversations.
    """
    parts: list[str] = []
    for cid in conversation_ids:
        parts.append(export_conversation(conn, cid, tag_filter=tag_filter))

    return "\n".join(parts)


def export_json(
    conn: sqlite3.Connection,
    conversation_ids: list[int],
    tag_filter: str | None = None,
) -> str:
    """Export conversations as a JSON string with structured data.

    Args:
        conn: Database connection.
        conversation_ids: List of conversation IDs to export.
        tag_filter: If set, only include messages that have tags of this type.

    Returns:
        JSON string with conversations, messages, and tags.
    """
    conversations = []
    for cid in conversation_ids:
        meta = _get_conversation_meta(conn, cid)
        if meta is None:
            continue

        messages = get_conversation_messages(conn, cid)

        if tag_filter:
            messages = [
                msg for msg in messages
                if any(t["tag_type"] == tag_filter for t in msg.get("tags", []))
            ]

        msg_list = []
        for msg in messages:
            tags = msg.get("tags", [])
            if tag_filter:
                tags = [t for t in tags if t["tag_type"] == tag_filter]
            msg_list.append({
                "message_id": msg.get("id"),
                "direction": msg.get("direction"),
                "role": msg.get("role"),
                "content": msg.get("content"),
                "tags": [
                    {
                        "tag_type": t.get("tag_type"),
                        "tag_value": t.get("tag_value"),
                        "pattern": t.get("pattern"),
                        "confidence": t.get("confidence"),
                    }
                    for t in tags
                ],
            })

        conversations.append({
            "conversation_id": cid,
            "endpoint": meta.get("endpoint"),
            "model": meta.get("model"),
            "provider": meta.get("provider"),
            "session_name": meta.get("session_name"),
            "started_at": meta.get("started_at"),
            "messages": msg_list,
        })

    return json.dumps({"conversations": conversations}, indent=2)


def export_csv(
    conn: sqlite3.Connection,
    conversation_ids: list[int],
    tag_filter: str | None = None,
    no_content: bool = False,
) -> str:
    """Export conversations as a CSV string.

    Columns: conversation_id, message_id, direction, role, content,
             tag_type, tag_value, pattern, confidence

    Args:
        conn: Database connection.
        conversation_ids: List of conversation IDs to export.
        tag_filter: If set, only include messages that have tags of this type.
        no_content: If True, omit the content column from CSV output.

    Returns:
        CSV string.
    """
    output = io.StringIO()
    writer = csv.writer(output)

    header = ["conversation_id", "message_id", "direction", "role"]
    if not no_content:
        header.append("content")
    header.extend(["tag_type", "tag_value", "pattern", "confidence"])
    writer.writerow(header)

    for cid in conversation_ids:
        messages = get_conversation_messages(conn, cid)

        if tag_filter:
            messages = [
                msg for msg in messages
                if any(t["tag_type"] == tag_filter for t in msg.get("tags", []))
            ]

        for msg in messages:
            tags = msg.get("tags", [])
            if tag_filter:
                tags = [t for t in tags if t["tag_type"] == tag_filter]

            base = [cid, msg.get("id"), msg.get("direction"), msg.get("role")]
            if not no_content:
                base.append(msg.get("content"))

            if tags:
                for t in tags:
                    writer.writerow(base + [
                        t.get("tag_type"),
                        t.get("tag_value"),
                        t.get("pattern"),
                        t.get("confidence"),
                    ])
            else:
                writer.writerow(base + ["", "", "", ""])

    return output.getvalue()


def export_session(
    conn: sqlite3.Connection,
    session_id: int,
    tag_filter: str | None = None,
    fmt: str = "markdown",
    no_content: bool = False,
) -> str:
    """Export ALL conversations in a session.

    Args:
        conn: Database connection.
        session_id: Session ID to export.
        tag_filter: If set, only include messages with tags of this type.
        fmt: Export format — "markdown", "json", or "csv".
        no_content: If True, omit content column from CSV output.

    Returns:
        Formatted string in the requested format.
    """
    convs = list_conversations(conn, session_id=session_id)
    conversation_ids = [c["id"] for c in convs]

    if not conversation_ids:
        if fmt == "json":
            return json.dumps({"conversations": []}, indent=2)
        elif fmt == "csv":
            output = io.StringIO()
            writer = csv.writer(output)
            header = ["conversation_id", "message_id", "direction", "role"]
            if not no_content:
                header.append("content")
            header.extend(["tag_type", "tag_value", "pattern", "confidence"])
            writer.writerow(header)
            return output.getvalue()
        else:
            return ""

    if fmt == "json":
        return export_json(conn, conversation_ids, tag_filter=tag_filter)
    elif fmt == "csv":
        return export_csv(conn, conversation_ids, tag_filter=tag_filter, no_content=no_content)
    else:
        return export_multiple(conn, conversation_ids, tag_filter=tag_filter)
