"""LLM API response parsers for OpenAI, Anthropic, Ollama, and MCP."""

import json
import re
from typing import Any

# URL patterns for provider detection
_OPENAI_PATTERNS = (
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/responses",
)

_ANTHROPIC_PATTERNS = ("/v1/messages",)

_OLLAMA_PATTERNS = (
    "/api/generate",
    "/api/chat",
)

_MCP_METHODS = frozenset({
    "tools/call",
    "tools/list",
    "resources/read",
    "resources/list",
    "prompts/get",
    "prompts/list",
    "sampling/createMessage",
    "initialize",
    "ping",
})


def _safe_json(body: Any) -> dict:
    """Parse body to dict, accepting str, bytes, or dict. Never raises."""
    if isinstance(body, dict):
        return body
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        try:
            result = json.loads(body)
            if isinstance(result, dict):
                return result
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def detect_provider(url: str, body: Any = None) -> str:
    """Detect LLM provider from URL pattern and optional request body.

    Returns one of: 'openai', 'anthropic', 'ollama', 'mcp', 'unknown'.
    """
    url = url or ""

    # Check body for MCP first (jsonrpc detection)
    if body is not None:
        parsed = _safe_json(body)
        if parsed.get("jsonrpc") == "2.0":
            method = parsed.get("method", "")
            if method in _MCP_METHODS:
                return "mcp"
            # Even without a known method, jsonrpc 2.0 with a method field is MCP-like
            if "method" in parsed:
                return "mcp"

    # Anthropic: check before OpenAI since /v1/messages is specific
    for pattern in _ANTHROPIC_PATTERNS:
        if pattern in url:
            return "anthropic"

    # Ollama-specific endpoints (not /v1/...)
    for pattern in _OLLAMA_PATTERNS:
        if pattern in url:
            return "ollama"

    # OpenAI patterns — also check if Ollama's OpenAI-compatible endpoint
    for pattern in _OPENAI_PATTERNS:
        if pattern in url:
            # Heuristic: if the host is NOT api.openai.com and looks local/custom,
            # could be Ollama's OpenAI-compatible mode. Check body for Ollama hints.
            if "api.openai.com" not in url:
                if body is not None:
                    parsed = _safe_json(body)
                    # Ollama OpenAI-compat often has non-OpenAI model names
                    model = parsed.get("model", "")
                    if model and "gpt" not in model.lower() and "o1" not in model.lower() and "o3" not in model.lower():
                        return "ollama"
            return "openai"

    return "unknown"


# ---------------------------------------------------------------------------
# OpenAI parsers
# ---------------------------------------------------------------------------

def parse_openai_request(body: Any) -> dict:
    """Parse an OpenAI chat/completion request body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    if "model" in data:
        result["model"] = data["model"]

    messages = data.get("messages", [])
    if messages:
        result["messages"] = messages
        # Extract last user message
        last_msg = messages[-1] if messages else {}
        result["role"] = last_msg.get("role", "user")
        result["content"] = last_msg.get("content", "")

    # For /v1/completions (non-chat)
    if "prompt" in data and "messages" not in data:
        result["content"] = data["prompt"]
        result["role"] = "user"

    return result


def parse_openai_response(body: Any) -> dict:
    """Parse an OpenAI chat/completion response body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    result["model"] = data.get("model")

    # Usage tokens
    usage = data.get("usage", {})
    if usage:
        result["tokens_in"] = usage.get("prompt_tokens")
        result["tokens_out"] = usage.get("completion_tokens")

    # Extract message from choices
    choices = data.get("choices", [])
    if choices:
        first = choices[0]
        message = first.get("message", {})
        if message:
            result["role"] = message.get("role", "assistant")
            result["content"] = message.get("content", "")
        # For /v1/completions (non-chat)
        elif "text" in first:
            result["role"] = "assistant"
            result["content"] = first["text"]

    # For /v1/responses endpoint
    if "output" in data and not choices:
        output = data["output"]
        if isinstance(output, list) and output:
            last = output[-1]
            if isinstance(last, dict):
                result["role"] = last.get("role", "assistant")
                content_parts = last.get("content", [])
                if isinstance(content_parts, list):
                    texts = [p.get("text", "") for p in content_parts if isinstance(p, dict) and p.get("type") == "output_text"]
                    result["content"] = "".join(texts) if texts else ""
                elif isinstance(content_parts, str):
                    result["content"] = content_parts

    return result


# ---------------------------------------------------------------------------
# Anthropic parsers
# ---------------------------------------------------------------------------

def parse_anthropic_request(body: Any) -> dict:
    """Parse an Anthropic messages API request body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    if "model" in data:
        result["model"] = data["model"]

    messages = data.get("messages", [])
    if messages:
        result["messages"] = messages
        last_msg = messages[-1] if messages else {}
        result["role"] = last_msg.get("role", "user")
        content = last_msg.get("content", "")
        # Anthropic content can be a list of content blocks
        if isinstance(content, list):
            texts = [
                block.get("text", "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            result["content"] = " ".join(texts)
        else:
            result["content"] = content

    return result


def parse_anthropic_response(body: Any) -> dict:
    """Parse an Anthropic messages API response body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    result["model"] = data.get("model")
    result["role"] = data.get("role", "assistant")

    # Content blocks
    content = data.get("content", [])
    if isinstance(content, list):
        texts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        result["content"] = " ".join(texts)
    elif isinstance(content, str):
        result["content"] = content
    else:
        result["content"] = ""

    # Usage
    usage = data.get("usage", {})
    if usage:
        result["tokens_in"] = usage.get("input_tokens")
        result["tokens_out"] = usage.get("output_tokens")

    return result


# ---------------------------------------------------------------------------
# Ollama parsers
# ---------------------------------------------------------------------------

def parse_ollama_request(body: Any) -> dict:
    """Parse an Ollama request body (both /api/generate and /api/chat formats)."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    if "model" in data:
        result["model"] = data["model"]

    # /api/chat format (has messages)
    messages = data.get("messages", [])
    if messages:
        result["messages"] = messages
        last_msg = messages[-1] if messages else {}
        result["role"] = last_msg.get("role", "user")
        result["content"] = last_msg.get("content", "")
        return result

    # /api/generate format (has prompt)
    if "prompt" in data:
        result["prompt"] = data["prompt"]
        result["content"] = data["prompt"]
        result["role"] = "user"

    return result


def parse_ollama_response(body: Any) -> dict:
    """Parse an Ollama response body (both /api/generate and /api/chat formats)."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    result["model"] = data.get("model")

    # /api/chat format
    message = data.get("message", {})
    if isinstance(message, dict) and message:
        result["role"] = message.get("role", "assistant")
        result["content"] = message.get("content", "")
    # /api/generate format
    elif "response" in data:
        result["role"] = "assistant"
        result["content"] = data["response"]
    else:
        result["role"] = "assistant"
        result["content"] = ""

    # Token counts
    result["tokens_in"] = data.get("prompt_eval_count")
    result["tokens_out"] = data.get("eval_count")

    return result


# ---------------------------------------------------------------------------
# MCP parsers
# ---------------------------------------------------------------------------

def parse_mcp_request(body: Any) -> dict:
    """Parse an MCP (JSON-RPC 2.0) request body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}
    result["method"] = data.get("method", "")

    params = data.get("params", {})
    if isinstance(params, dict):
        # tools/call has name + arguments
        if "name" in params:
            result["tool_name"] = params["name"]
        if "arguments" in params:
            result["arguments"] = params["arguments"]

    return result


def parse_mcp_response(body: Any) -> dict:
    """Parse an MCP (JSON-RPC 2.0) response body."""
    data = _safe_json(body)
    if not data:
        return {}

    result: dict[str, Any] = {}

    # Check for error response
    if "error" in data:
        error = data["error"]
        result["is_error"] = True
        if isinstance(error, dict):
            result["content"] = error.get("message", str(error))
        else:
            result["content"] = str(error)
        return result

    result["is_error"] = False

    # Success result
    res = data.get("result", {})
    if isinstance(res, dict):
        # Check isError in result
        if res.get("isError", False):
            result["is_error"] = True

        # Content blocks
        content_blocks = res.get("content", [])
        if isinstance(content_blocks, list):
            texts = [
                block.get("text", "")
                for block in content_blocks
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            result["content"] = "\n".join(texts)
        elif isinstance(content_blocks, str):
            result["content"] = content_blocks
        else:
            result["content"] = ""
    else:
        result["content"] = str(res) if res else ""

    return result


# ---------------------------------------------------------------------------
# Unified dispatch
# ---------------------------------------------------------------------------

_REQUEST_PARSERS = {
    "openai": parse_openai_request,
    "anthropic": parse_anthropic_request,
    "ollama": parse_ollama_request,
    "mcp": parse_mcp_request,
}

_RESPONSE_PARSERS = {
    "openai": parse_openai_response,
    "anthropic": parse_anthropic_response,
    "ollama": parse_ollama_response,
    "mcp": parse_mcp_response,
}


def parse_request(url: str, body: Any, provider: str | None = None) -> dict:
    """Parse a request body using the appropriate provider parser.

    If provider is not given, detect it from the URL and body.
    """
    if not provider:
        provider = detect_provider(url, body)

    parser = _REQUEST_PARSERS.get(provider)
    if parser:
        try:
            return parser(body)
        except Exception:
            return {}
    return {}


def parse_response(url: str, body: Any, provider: str | None = None) -> dict:
    """Parse a response body using the appropriate provider parser.

    If provider is not given, detect it from the URL.
    """
    if not provider:
        provider = detect_provider(url)

    parser = _RESPONSE_PARSERS.get(provider)
    if parser:
        try:
            return parser(body)
        except Exception:
            return {}
    return {}
