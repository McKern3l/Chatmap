"""MCP (Model Context Protocol) server for Chatmap — JSON-RPC 2.0 over stdio."""

import json
import sys

from chatmap.db import (
    diff_sessions,
    get_conversation_messages,
    get_db,
    get_stats,
    get_tags,
    init_db,
    search_messages,
)

TOOL_DEFINITIONS = [
    {
        "name": "chatmap_search",
        "description": "Full-text search across captured LLM messages.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "tag_type": {"type": "string", "description": "Filter by tag type"},
                "provider": {"type": "string", "description": "Filter by provider"},
                "limit": {"type": "integer", "description": "Max results (default 50)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "chatmap_tags",
        "description": "List tags with message and conversation context.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tag_type": {"type": "string", "description": "Filter by tag type"},
                "conversation_id": {"type": "integer", "description": "Filter by conversation"},
            },
        },
    },
    {
        "name": "chatmap_stats",
        "description": "Summary statistics for the chatmap database.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "chatmap_sessions",
        "description": "List all capture sessions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "chatmap_show",
        "description": "Show all messages in a conversation with their tags.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "integer", "description": "Conversation ID"},
            },
            "required": ["conversation_id"],
        },
    },
    {
        "name": "chatmap_diff",
        "description": "Compare tag profiles between two sessions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_a": {"type": "integer", "description": "First session ID"},
                "session_b": {"type": "integer", "description": "Second session ID"},
            },
            "required": ["session_a", "session_b"],
        },
    },
]

SERVER_INFO = {
    "name": "chatmap",
    "version": "0.4.0",
}

CAPABILITIES = {
    "tools": {},
}


def _list_sessions(conn):
    """Query sessions table directly."""
    rows = conn.execute(
        "SELECT id, name, started_at, ended_at, metadata FROM sessions ORDER BY started_at DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def _handle_tool_call(conn, name, arguments):
    """Dispatch a tool call to the appropriate db function."""
    if name == "chatmap_search":
        kwargs = {"query": arguments["query"]}
        if "tag_type" in arguments:
            kwargs["tag_type"] = arguments["tag_type"]
        if "provider" in arguments:
            kwargs["provider"] = arguments["provider"]
        if "limit" in arguments:
            kwargs["limit"] = arguments["limit"]
        return search_messages(conn, **kwargs)

    if name == "chatmap_tags":
        kwargs = {}
        if "tag_type" in arguments:
            kwargs["tag_type"] = arguments["tag_type"]
        if "conversation_id" in arguments:
            kwargs["conversation_id"] = arguments["conversation_id"]
        return get_tags(conn, **kwargs)

    if name == "chatmap_stats":
        return get_stats(conn)

    if name == "chatmap_sessions":
        return _list_sessions(conn)

    if name == "chatmap_show":
        return get_conversation_messages(conn, arguments["conversation_id"])

    if name == "chatmap_diff":
        result = diff_sessions(conn, arguments["session_a"], arguments["session_b"])
        # Convert sets to lists for JSON serialization
        return {
            "tags_only_a": sorted(result["tags_only_a"]),
            "tags_only_b": sorted(result["tags_only_b"]),
            "tags_both": sorted(result["tags_both"]),
            "count_diff_by_type": result["count_diff_by_type"],
        }

    return None


def _make_error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _handle_request(conn, request):
    """Process a single JSON-RPC 2.0 request and return a response dict."""
    if not isinstance(request, dict):
        return _make_error(None, -32600, "Invalid Request")

    req_id = request.get("id")
    method = request.get("method")

    if not method or not isinstance(method, str):
        return _make_error(req_id, -32600, "Invalid Request: missing method")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": SERVER_INFO,
                "capabilities": CAPABILITIES,
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOL_DEFINITIONS},
        }

    if method == "tools/call":
        params = request.get("params", {})
        tool_name = params.get("name")
        arguments = params.get("arguments", {})

        result = _handle_tool_call(conn, tool_name, arguments)
        if result is None:
            return _make_error(req_id, -32602, f"Unknown tool: {tool_name}")

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result, default=str)}],
            },
        }

    return _make_error(req_id, -32601, f"Method not found: {method}")


def main(db_path: str | None = None):
    """Run the MCP server, reading JSON-RPC from stdin and writing to stdout."""
    conn = get_db(db_path)
    init_db(conn)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = _make_error(None, -32700, "Parse error")
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
            continue

        response = _handle_request(conn, request)
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Chatmap MCP server")
    parser.add_argument("--db", help="Path to chatmap database")
    args = parser.parse_args()
    main(db_path=args.db)
