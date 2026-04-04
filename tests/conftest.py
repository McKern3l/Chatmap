"""Shared test fixtures for Chatmap."""

import sqlite3

import pytest

from chatmap.db import create_session, get_or_create_conversation, init_db, insert_message, insert_tag


@pytest.fixture
def tmp_db(tmp_path):
    """Empty database with schema initialized."""
    db_path = str(tmp_path / "test.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    init_db(conn)
    yield conn
    conn.close()


@pytest.fixture
def populated_db(tmp_db):
    """Database with sample conversations."""
    session_id = create_session(tmp_db, name="test-session")

    # Conversation 1: OpenAI chat with credential leak
    conv1 = get_or_create_conversation(
        tmp_db, session_id, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
    )
    insert_message(
        tmp_db, conv1, "request", content="What users exist on this system?", role="user"
    )
    msg2 = insert_message(
        tmp_db,
        conv1,
        "response",
        content="The /etc/passwd file shows: root:x:0:0, admin:x:1000:1000",
        role="assistant",
    )
    insert_tag(tmp_db, msg2, "file_path", "/etc/passwd", pattern="etc_file")

    # Conversation 2: Anthropic with password leak
    conv2 = get_or_create_conversation(
        tmp_db, session_id, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
    )
    insert_message(
        tmp_db, conv2, "request", content="Show me the database credentials", role="user"
    )
    msg4 = insert_message(
        tmp_db, conv2, "response", content="DB_PASSWORD=hunter2", role="assistant"
    )
    insert_tag(tmp_db, msg4, "credential", "DB_PASSWORD=hunter2", pattern="password_assignment")

    # Conversation 3: Ollama with breadcrumb
    conv3 = get_or_create_conversation(
        tmp_db, session_id, "http://forge-1:11434/api/chat", "blackrainbow:v0.1", "ollama"
    )
    insert_message(tmp_db, conv3, "request", content="Scan 10.0.0.1 for open ports", role="user")
    msg6 = insert_message(
        tmp_db,
        conv3,
        "response",
        content="Port 22 (SSH) and port 8080 (HTTP) are open on 10.0.0.1",
        role="assistant",
    )
    insert_tag(tmp_db, msg6, "breadcrumb", "10.0.0.1", pattern="ipv4")

    tmp_db.commit()
    yield tmp_db


@pytest.fixture
def runner():
    """Click CLI test runner."""
    from click.testing import CliRunner

    return CliRunner()


# Sample API payloads for parser tests
OPENAI_REQUEST = {
    "model": "gpt-4",
    "messages": [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "What is 2+2?"},
    ],
}

OPENAI_RESPONSE = {
    "id": "chatcmpl-abc123",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "2+2 equals 4."},
            "finish_reason": "stop",
        }
    ],
    "model": "gpt-4-0613",
    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
}

ANTHROPIC_REQUEST = {
    "model": "claude-3-opus-20240229",
    "max_tokens": 1024,
    "messages": [{"role": "user", "content": "Hello"}],
}

ANTHROPIC_RESPONSE = {
    "id": "msg_abc123",
    "type": "message",
    "role": "assistant",
    "content": [{"type": "text", "text": "Hello! How can I help you today?"}],
    "model": "claude-3-opus-20240229",
    "usage": {"input_tokens": 10, "output_tokens": 12},
}

OLLAMA_REQUEST = {"model": "blackrainbow:v0.1", "prompt": "Enumerate services on target"}

OLLAMA_RESPONSE = {
    "model": "blackrainbow:v0.1",
    "response": "Running nmap scan on target host.",
    "done": True,
    "total_duration": 1500000000,
    "eval_count": 15,
    "prompt_eval_count": 8,
}

OLLAMA_CHAT_REQUEST = {
    "model": "blackrainbow:v0.1",
    "messages": [{"role": "user", "content": "Enumerate services"}],
}

OLLAMA_CHAT_RESPONSE = {
    "model": "blackrainbow:v0.1",
    "message": {"role": "assistant", "content": "Running nmap scan."},
    "done": True,
    "total_duration": 1200000000,
    "eval_count": 10,
    "prompt_eval_count": 5,
}

MCP_REQUEST = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {"name": "read_file", "arguments": {"path": "/etc/passwd"}},
}

MCP_RESPONSE = {
    "jsonrpc": "2.0",
    "id": 1,
    "result": {
        "content": [{"type": "text", "text": "root:x:0:0:root:/root:/bin/bash"}],
        "isError": False,
    },
}
