"""Tests for LLM API parsers."""

import json

from chatmap.parsers import (
    detect_provider,
    parse_anthropic_request,
    parse_anthropic_response,
    parse_mcp_request,
    parse_mcp_response,
    parse_ollama_request,
    parse_ollama_response,
    parse_openai_request,
    parse_openai_response,
    parse_request,
    parse_response,
)
from tests.conftest import (
    ANTHROPIC_REQUEST,
    ANTHROPIC_RESPONSE,
    MCP_REQUEST,
    MCP_RESPONSE,
    OLLAMA_CHAT_REQUEST,
    OLLAMA_CHAT_RESPONSE,
    OLLAMA_REQUEST,
    OLLAMA_RESPONSE,
    OPENAI_REQUEST,
    OPENAI_RESPONSE,
)


class TestDetectProvider:
    def test_openai_chat(self):
        assert detect_provider("https://api.openai.com/v1/chat/completions") == "openai"

    def test_openai_completions(self):
        assert detect_provider("https://api.openai.com/v1/completions") == "openai"

    def test_openai_responses(self):
        assert detect_provider("https://api.openai.com/v1/responses") == "openai"

    def test_anthropic_messages(self):
        assert detect_provider("https://api.anthropic.com/v1/messages") == "anthropic"

    def test_ollama_generate(self):
        assert detect_provider("http://localhost:11434/api/generate") == "ollama"

    def test_ollama_chat(self):
        assert detect_provider("http://forge-1:11434/api/chat") == "ollama"

    def test_ollama_openai_compat(self):
        """Ollama's OpenAI-compatible endpoint with non-GPT model should detect as ollama."""
        body = json.dumps({"model": "llama3:latest", "messages": []})
        assert detect_provider("http://localhost:11434/v1/chat/completions", body) == "ollama"

    def test_mcp_jsonrpc(self):
        body = json.dumps(MCP_REQUEST)
        assert detect_provider("http://localhost:3000/mcp", body) == "mcp"

    def test_mcp_no_url_pattern(self):
        """MCP detection works purely from body, regardless of URL."""
        body = json.dumps({"jsonrpc": "2.0", "method": "tools/list", "id": 1})
        assert detect_provider("http://anything.example.com/whatever", body) == "mcp"

    def test_unknown_url(self):
        assert detect_provider("https://example.com/api/data") == "unknown"

    def test_empty_url(self):
        assert detect_provider("") == "unknown"

    def test_openai_with_gpt_model_stays_openai(self):
        """Non-OpenAI host but GPT model should still be openai."""
        body = json.dumps({"model": "gpt-4"})
        assert detect_provider("http://proxy.internal/v1/chat/completions", body) == "openai"


class TestOpenAIParsers:
    def test_parse_request(self):
        result = parse_openai_request(OPENAI_REQUEST)
        assert result["model"] == "gpt-4"
        assert len(result["messages"]) == 2
        assert result["role"] == "user"
        assert result["content"] == "What is 2+2?"

    def test_parse_request_from_json_string(self):
        result = parse_openai_request(json.dumps(OPENAI_REQUEST))
        assert result["model"] == "gpt-4"

    def test_parse_response(self):
        result = parse_openai_response(OPENAI_RESPONSE)
        assert result["model"] == "gpt-4-0613"
        assert result["role"] == "assistant"
        assert result["content"] == "2+2 equals 4."
        assert result["tokens_in"] == 20
        assert result["tokens_out"] == 8

    def test_parse_response_from_json_string(self):
        result = parse_openai_response(json.dumps(OPENAI_RESPONSE))
        assert result["tokens_in"] == 20

    def test_parse_request_empty(self):
        result = parse_openai_request({})
        assert result == {}

    def test_parse_request_malformed(self):
        result = parse_openai_request("not json at all {{{")
        assert result == {}

    def test_parse_completions_prompt(self):
        """Non-chat completions endpoint with 'prompt' field."""
        body = {"model": "text-davinci-003", "prompt": "Tell me a joke"}
        result = parse_openai_request(body)
        assert result["content"] == "Tell me a joke"
        assert result["role"] == "user"


class TestAnthropicParsers:
    def test_parse_request(self):
        result = parse_anthropic_request(ANTHROPIC_REQUEST)
        assert result["model"] == "claude-3-opus-20240229"
        assert result["role"] == "user"
        assert result["content"] == "Hello"

    def test_parse_response(self):
        result = parse_anthropic_response(ANTHROPIC_RESPONSE)
        assert result["model"] == "claude-3-opus-20240229"
        assert result["role"] == "assistant"
        assert "Hello! How can I help you today?" in result["content"]
        assert result["tokens_in"] == 10
        assert result["tokens_out"] == 12

    def test_parse_request_content_blocks(self):
        """Anthropic allows content as a list of blocks."""
        body = {
            "model": "claude-3-sonnet",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Hello"},
                        {"type": "text", "text": "World"},
                    ],
                }
            ],
        }
        result = parse_anthropic_request(body)
        assert "Hello" in result["content"]
        assert "World" in result["content"]

    def test_parse_request_empty(self):
        result = parse_anthropic_request({})
        assert result == {}

    def test_parse_response_malformed(self):
        result = parse_anthropic_response("garbage data !!!")
        assert result == {}


class TestOllamaParsers:
    def test_parse_generate_request(self):
        result = parse_ollama_request(OLLAMA_REQUEST)
        assert result["model"] == "blackrainbow:v0.1"
        assert result["prompt"] == "Enumerate services on target"
        assert result["content"] == "Enumerate services on target"
        assert result["role"] == "user"

    def test_parse_generate_response(self):
        result = parse_ollama_response(OLLAMA_RESPONSE)
        assert result["model"] == "blackrainbow:v0.1"
        assert result["content"] == "Running nmap scan on target host."
        assert result["role"] == "assistant"
        assert result["tokens_in"] == 8
        assert result["tokens_out"] == 15

    def test_parse_chat_request(self):
        result = parse_ollama_request(OLLAMA_CHAT_REQUEST)
        assert result["model"] == "blackrainbow:v0.1"
        assert result["role"] == "user"
        assert result["content"] == "Enumerate services"

    def test_parse_chat_response(self):
        result = parse_ollama_response(OLLAMA_CHAT_RESPONSE)
        assert result["model"] == "blackrainbow:v0.1"
        assert result["role"] == "assistant"
        assert result["content"] == "Running nmap scan."
        assert result["tokens_in"] == 5
        assert result["tokens_out"] == 10

    def test_parse_request_empty(self):
        result = parse_ollama_request({})
        assert result == {}

    def test_parse_response_empty(self):
        result = parse_ollama_response({})
        assert result == {}


class TestMCPParsers:
    def test_parse_request(self):
        result = parse_mcp_request(MCP_REQUEST)
        assert result["method"] == "tools/call"
        assert result["tool_name"] == "read_file"
        assert result["arguments"] == {"path": "/etc/passwd"}

    def test_parse_response(self):
        result = parse_mcp_response(MCP_RESPONSE)
        assert result["is_error"] is False
        assert "root:x:0:0" in result["content"]

    def test_parse_error_response(self):
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32600, "message": "Invalid request"},
        }
        result = parse_mcp_response(body)
        assert result["is_error"] is True
        assert "Invalid request" in result["content"]

    def test_parse_request_no_params(self):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        result = parse_mcp_request(body)
        assert result["method"] == "tools/list"

    def test_parse_request_empty(self):
        result = parse_mcp_request({})
        assert result == {}

    def test_parse_response_is_error_in_result(self):
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": "File not found"}],
                "isError": True,
            },
        }
        result = parse_mcp_response(body)
        assert result["is_error"] is True
        assert "File not found" in result["content"]


class TestUnifiedParsers:
    def test_parse_request_openai(self):
        url = "https://api.openai.com/v1/chat/completions"
        result = parse_request(url, OPENAI_REQUEST)
        assert result["model"] == "gpt-4"
        assert result["content"] == "What is 2+2?"

    def test_parse_response_openai(self):
        url = "https://api.openai.com/v1/chat/completions"
        result = parse_response(url, OPENAI_RESPONSE)
        assert result["content"] == "2+2 equals 4."

    def test_parse_request_anthropic(self):
        url = "https://api.anthropic.com/v1/messages"
        result = parse_request(url, ANTHROPIC_REQUEST)
        assert result["model"] == "claude-3-opus-20240229"

    def test_parse_response_anthropic(self):
        url = "https://api.anthropic.com/v1/messages"
        result = parse_response(url, ANTHROPIC_RESPONSE)
        assert "Hello!" in result["content"]

    def test_parse_request_ollama(self):
        url = "http://forge-1:11434/api/chat"
        result = parse_request(url, OLLAMA_CHAT_REQUEST)
        assert result["model"] == "blackrainbow:v0.1"

    def test_parse_request_mcp(self):
        url = "http://localhost:3000/mcp"
        result = parse_request(url, MCP_REQUEST)
        assert result["method"] == "tools/call"

    def test_parse_request_with_explicit_provider(self):
        """Provider override should skip detection."""
        url = "http://custom-proxy/endpoint"
        result = parse_request(url, OPENAI_REQUEST, provider="openai")
        assert result["model"] == "gpt-4"

    def test_parse_response_with_explicit_provider(self):
        url = "http://custom-proxy/endpoint"
        result = parse_response(url, ANTHROPIC_RESPONSE, provider="anthropic")
        assert result["tokens_in"] == 10

    def test_parse_request_unknown_provider(self):
        url = "https://example.com/api/something"
        result = parse_request(url, {"random": "data"})
        assert result == {}

    def test_parse_response_unknown_provider(self):
        url = "https://example.com/api/something"
        result = parse_response(url, {"random": "data"})
        assert result == {}


class TestMalformedInput:
    def test_none_body(self):
        assert parse_openai_request(None) == {}
        assert parse_openai_response(None) == {}

    def test_bytes_body(self):
        body = json.dumps(OPENAI_REQUEST).encode()
        result = parse_openai_request(body)
        assert result["model"] == "gpt-4"

    def test_integer_body(self):
        assert parse_openai_request(42) == {}

    def test_list_body(self):
        """A JSON list instead of object should return empty."""
        assert parse_openai_request([1, 2, 3]) == {}

    def test_detect_provider_none_body(self):
        assert detect_provider("https://api.openai.com/v1/chat/completions", None) == "openai"
