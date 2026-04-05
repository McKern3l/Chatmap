"""Import conversation logs from files into the Chatmap database."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from chatmap.db import (
    create_session,
    get_or_create_conversation,
    insert_message,
    insert_tag,
)
from chatmap.tagger import AutoTagger


_CC_TYPES = frozenset(("user", "assistant", "progress", "system", "file-history-snapshot"))


def _is_claude_code_line(obj: dict) -> bool:
    """Check if a JSONL object looks like a Claude Code session line."""
    if not isinstance(obj, dict):
        return False
    cc_type = obj.get("type")
    if cc_type not in _CC_TYPES:
        return False
    # CC lines have sessionId, uuid, or messageId (for file-history-snapshot).
    if obj.get("sessionId") or obj.get("uuid") or obj.get("messageId"):
        return True
    return False


def _detect_format(path: str) -> str:
    """Detect file format from extension and content.

    Returns: 'claude-code', 'jsonl', 'json', or 'chatgpt'.
    """
    p = Path(path)
    suffix = p.suffix.lower()

    # JSONL by extension — but check if it's Claude Code format.
    # Check up to 5 lines since the first lines may be non-message types.
    if suffix == ".jsonl":
        try:
            with open(path, encoding="utf-8") as f:
                checked = 0
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if _is_claude_code_line(obj):
                        return "claude-code"
                    checked += 1
                    if checked >= 5:
                        break
        except OSError:
            pass
        return "jsonl"

    # For .json files, peek at content structure.
    if suffix == ".json":
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return "json"  # Default to json, will fail gracefully later.

        # ChatGPT export has a top-level list where items have a "mapping" key.
        if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
            if "mapping" in data[0]:
                return "chatgpt"

        return "json"

    # Fall back to content sniffing.
    try:
        with open(path, encoding="utf-8") as f:
            first_line = f.readline().strip()
    except OSError:
        return "json"

    if first_line.startswith("["):
        # Could be json array or chatgpt.
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                if "mapping" in data[0]:
                    return "chatgpt"
        except (json.JSONDecodeError, OSError):
            pass
        return "json"

    if first_line.startswith("{"):
        # Check for Claude Code format — scan up to 5 lines.
        try:
            with open(path, encoding="utf-8") as f:
                for i, raw in enumerate(f):
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if _is_claude_code_line(obj):
                        return "claude-code"
                    if i >= 4:
                        break
        except json.JSONDecodeError:
            pass
        return "jsonl"

    return "json"


def _tag_message(conn: sqlite3.Connection, message_id: int, content: str, tagger: AutoTagger) -> int:
    """Run tagger on content and insert tags. Returns number of tags inserted."""
    if not content:
        return 0
    tags = tagger.scan(content)
    for tag in tags:
        insert_tag(
            conn,
            message_id,
            tag["tag_type"],
            tag["tag_value"],
            pattern=tag.get("pattern"),
            context=tag.get("context"),
            confidence=tag.get("confidence", 1.0),
        )
    return len(tags)


def _extract_cc_text(content) -> str:
    """Extract readable text from a Claude Code message content field.

    Content can be a string or a list of content blocks. Extracts text and
    tool_use/tool_result blocks as structured summaries.
    """
    if isinstance(content, str):
        return content

    if not isinstance(content, list):
        return ""

    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type", "")

        if btype == "text":
            text = block.get("text", "")
            if text:
                parts.append(text)

        elif btype == "tool_use":
            name = block.get("name", "unknown")
            tool_input = block.get("input", {})
            # Capture the most useful fields from tool inputs.
            if name in ("Bash", "bash"):
                cmd = tool_input.get("command", "")
                parts.append(f"[tool_use: {name}] {cmd}")
            elif name in ("Read", "read"):
                fp = tool_input.get("file_path", "")
                parts.append(f"[tool_use: {name}] {fp}")
            elif name in ("Edit", "edit"):
                fp = tool_input.get("file_path", "")
                parts.append(f"[tool_use: {name}] {fp}")
            elif name in ("Write", "write"):
                fp = tool_input.get("file_path", "")
                parts.append(f"[tool_use: {name}] {fp}")
            elif name in ("Grep", "grep"):
                pattern = tool_input.get("pattern", "")
                parts.append(f"[tool_use: {name}] {pattern}")
            elif name in ("Glob", "glob"):
                pattern = tool_input.get("pattern", "")
                parts.append(f"[tool_use: {name}] {pattern}")
            else:
                # Generic tool use — serialize input compactly.
                try:
                    inp_str = json.dumps(tool_input, separators=(",", ":"))
                    if len(inp_str) > 500:
                        inp_str = inp_str[:500] + "..."
                except (TypeError, ValueError):
                    inp_str = str(tool_input)[:500]
                parts.append(f"[tool_use: {name}] {inp_str}")

        elif btype == "tool_result":
            result_content = block.get("content", "")
            if isinstance(result_content, str):
                if result_content:
                    parts.append(f"[tool_result] {result_content}")
            elif isinstance(result_content, list):
                for item in result_content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        text = item.get("text", "")
                        if text:
                            parts.append(f"[tool_result] {text}")

        # Skip 'thinking' blocks — internal reasoning, not content.

    return "\n".join(parts)


def _import_claude_code(conn: sqlite3.Connection, path: str, session_id: int, tagger: AutoTagger) -> dict:
    """Import Claude Code session JSONL format.

    Claude Code session files contain JSONL with each line having:
    - type: 'user' | 'assistant' | 'progress' | 'system' | 'file-history-snapshot'
    - message.role: 'user' | 'assistant'
    - message.content: str or list of content blocks (text, tool_use, tool_result, thinking)
    - timestamp (ISO or epoch ms)
    - sessionId, cwd, message.model (on assistant messages)

    Returns: {'conversations': int, 'messages': int, 'tags': int, 'errors': int}
    """
    stats = {"conversations": 0, "messages": 0, "tags": 0, "errors": 0}

    conv_id = None
    model_name = None
    model_set_on_conv = False

    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                stats["errors"] += 1
                continue

            if not isinstance(obj, dict):
                stats["errors"] += 1
                continue

            line_type = obj.get("type")

            # Only process user and assistant message lines.
            if line_type not in ("user", "assistant"):
                continue

            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue

            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue

            raw_content = msg.get("content", "")
            content = _extract_cc_text(raw_content)
            if not content:
                continue

            # Pick up model from assistant messages.
            msg_model = msg.get("model")
            if msg_model:
                model_name = msg_model

            # Create conversation on first valid message.
            if conv_id is None:
                session_uuid = obj.get("sessionId", "unknown")
                endpoint = f"claude-code/{session_uuid}"
                conv_id = get_or_create_conversation(
                    conn, session_id, endpoint, model_name, "anthropic"
                )
                stats["conversations"] = 1

            # Update conversation model once we discover it (first assistant message).
            if model_name and conv_id is not None and not model_set_on_conv:
                conn.execute(
                    "UPDATE conversations SET model = ? WHERE id = ?",
                    (model_name, conv_id),
                )
                model_set_on_conv = True

            direction = "response" if role == "assistant" else "request"

            msg_id = insert_message(
                conn,
                conv_id,
                direction,
                role=role,
                content=content,
                model=model_name,
            )
            stats["messages"] += 1

            tag_count = _tag_message(conn, msg_id, content, tagger)
            stats["tags"] += tag_count

    return stats


def _import_jsonl(conn: sqlite3.Connection, path: str, session_id: int, tagger: AutoTagger) -> dict:
    """Import JSONL format: each line is a JSON object with {role, content}.

    Returns: {'conversations': int, 'messages': int, 'tags': int, 'errors': int}
    """
    stats = {"conversations": 0, "messages": 0, "tags": 0, "errors": 0}

    # All messages in a JSONL file go into one conversation.
    conv_id = None

    with open(path, encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                stats["errors"] += 1
                continue

            if not isinstance(obj, dict):
                stats["errors"] += 1
                continue

            role = obj.get("role")
            content = obj.get("content", "")
            if role is None:
                stats["errors"] += 1
                continue

            # Create conversation on first valid message.
            if conv_id is None:
                endpoint = obj.get("endpoint", "imported/jsonl")
                model = obj.get("model")
                provider = obj.get("provider", "imported")
                conv_id = get_or_create_conversation(conn, session_id, endpoint, model, provider)
                stats["conversations"] = 1

            # Determine direction from role.
            direction = "response" if role in ("assistant", "system") else "request"

            msg_id = insert_message(
                conn,
                conv_id,
                direction,
                role=role,
                content=content,
                model=obj.get("model"),
            )
            stats["messages"] += 1

            tag_count = _tag_message(conn, msg_id, content, tagger)
            stats["tags"] += tag_count

    return stats


def _import_json(conn: sqlite3.Connection, path: str, session_id: int, tagger: AutoTagger) -> dict:
    """Import JSON format: array of conversation objects, each with a 'messages' array.

    Also handles a flat array of message objects (no 'messages' key).

    Returns: {'conversations': int, 'messages': int, 'tags': int, 'errors': int}
    """
    stats = {"conversations": 0, "messages": 0, "tags": 0, "errors": 0}

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        stats["errors"] += 1
        return stats

    if not isinstance(data, list):
        stats["errors"] += 1
        return stats

    # Check if this is a flat array of messages (each has 'role') or array of conversations.
    if len(data) > 0 and isinstance(data[0], dict) and "role" in data[0] and "messages" not in data[0]:
        # Flat array of messages — treat as one conversation.
        conversations = [{"messages": data}]
    else:
        conversations = data

    for conv_obj in conversations:
        if not isinstance(conv_obj, dict):
            stats["errors"] += 1
            continue

        messages = conv_obj.get("messages", [])
        if not isinstance(messages, list) or not messages:
            stats["errors"] += 1
            continue

        endpoint = conv_obj.get("endpoint", "imported/json")
        model = conv_obj.get("model")
        provider = conv_obj.get("provider", "imported")

        conv_id = get_or_create_conversation(conn, session_id, endpoint, model, provider)
        stats["conversations"] += 1

        for msg_obj in messages:
            if not isinstance(msg_obj, dict):
                stats["errors"] += 1
                continue

            role = msg_obj.get("role")
            content = msg_obj.get("content", "")
            if role is None:
                stats["errors"] += 1
                continue

            direction = "response" if role in ("assistant", "system") else "request"

            msg_id = insert_message(
                conn,
                conv_id,
                direction,
                role=role,
                content=content,
                model=msg_obj.get("model") or model,
            )
            stats["messages"] += 1

            tag_count = _tag_message(conn, msg_id, content, tagger)
            stats["tags"] += tag_count

    return stats


def _import_chatgpt(conn: sqlite3.Connection, path: str, session_id: int, tagger: AutoTagger) -> dict:
    """Import ChatGPT data export format.

    The export is a JSON array where each item has:
    - title: conversation title
    - mapping: dict of node_id -> {message: {author: {role}, content: {parts}}, parent, children}

    Returns: {'conversations': int, 'messages': int, 'tags': int, 'errors': int}
    """
    stats = {"conversations": 0, "messages": 0, "tags": 0, "errors": 0}

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        stats["errors"] += 1
        return stats

    if not isinstance(data, list):
        stats["errors"] += 1
        return stats

    for conv_export in data:
        if not isinstance(conv_export, dict) or "mapping" not in conv_export:
            stats["errors"] += 1
            continue

        title = conv_export.get("title", "ChatGPT Conversation")
        mapping = conv_export.get("mapping", {})

        # Walk the mapping tree to extract messages in order.
        # Find root node (one with no parent or parent not in mapping).
        ordered_messages = _walk_chatgpt_mapping(mapping)

        if not ordered_messages:
            stats["errors"] += 1
            continue

        endpoint = "chatgpt/export"
        model = conv_export.get("default_model_slug")
        conv_id = get_or_create_conversation(conn, session_id, endpoint, model, "openai")
        stats["conversations"] += 1

        for msg_data in ordered_messages:
            role = msg_data.get("role", "unknown")
            content = msg_data.get("content", "")
            if not content:
                continue

            direction = "response" if role in ("assistant", "system") else "request"

            msg_id = insert_message(
                conn,
                conv_id,
                direction,
                role=role,
                content=content,
                model=model,
            )
            stats["messages"] += 1

            tag_count = _tag_message(conn, msg_id, content, tagger)
            stats["tags"] += tag_count

    return stats


def _walk_chatgpt_mapping(mapping: dict) -> list[dict]:
    """Walk a ChatGPT mapping tree and return messages in order.

    Each node has: message (optional), parent, children.
    """
    if not mapping:
        return []

    # Find root: a node whose parent is None or not in the mapping.
    root_id = None
    for node_id, node in mapping.items():
        parent = node.get("parent")
        if parent is None or parent not in mapping:
            root_id = node_id
            break

    if root_id is None:
        return []

    # BFS/DFS from root following children.
    messages: list[dict] = []
    queue = [root_id]
    visited: set[str] = set()

    while queue:
        node_id = queue.pop(0)
        if node_id in visited:
            continue
        visited.add(node_id)

        node = mapping.get(node_id, {})
        msg = node.get("message")
        if msg and isinstance(msg, dict):
            author = msg.get("author", {})
            role = author.get("role", "unknown") if isinstance(author, dict) else "unknown"
            content_obj = msg.get("content", {})
            if isinstance(content_obj, dict):
                parts = content_obj.get("parts", [])
                content = "\n".join(str(p) for p in parts if p)
            elif isinstance(content_obj, str):
                content = content_obj
            else:
                content = ""

            if content and role in ("user", "assistant", "system"):
                messages.append({"role": role, "content": content})

        children = node.get("children", [])
        queue.extend(children)

    return messages


def import_file(
    conn: sqlite3.Connection,
    path: str,
    fmt: str = "auto",
    session_name: str | None = None,
    custom_patterns_path: str | None = None,
) -> dict:
    """Import conversations from a file.

    Args:
        conn: Database connection.
        path: Path to the file to import.
        fmt: Format hint ('auto', 'jsonl', 'json', 'chatgpt', 'claude-code').
        session_name: Optional session name. Defaults to filename.
        custom_patterns_path: Optional path to YAML custom patterns file.

    Returns:
        {'conversations': int, 'messages': int, 'tags': int, 'errors': int}
    """
    p = Path(path)
    if session_name is None:
        session_name = f"import-{p.stem}"

    session_id = create_session(conn, name=session_name)
    tagger = AutoTagger(custom_patterns_path=custom_patterns_path)

    if fmt == "auto":
        fmt = _detect_format(path)

    if fmt == "claude-code":
        return _import_claude_code(conn, path, session_id, tagger)
    elif fmt == "jsonl":
        return _import_jsonl(conn, path, session_id, tagger)
    elif fmt == "chatgpt":
        return _import_chatgpt(conn, path, session_id, tagger)
    else:
        return _import_json(conn, path, session_id, tagger)
