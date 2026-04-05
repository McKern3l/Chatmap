"""mitmproxy addon for intercepting LLM API traffic."""

import json
import sys
import time
from pathlib import Path

from chatmap.db import (
    DB_SIZE_WARN_MB,
    create_session,
    end_session,
    get_db,
    get_db_size,
    get_or_create_conversation,
    init_db,
    insert_message,
    insert_tag,
)
from chatmap.parsers import detect_provider, parse_request, parse_response
from chatmap.tagger import AutoTagger

# Known LLM API URL fragments that signal interceptable traffic
_LLM_URL_FRAGMENTS = (
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/responses",
    "/v1/messages",
    "/api/generate",
    "/api/chat",
)

# Headers that carry credentials — redact before storage
_SENSITIVE_HEADERS = frozenset({
    "authorization",
    "x-api-key",
    "api-key",
    "x-auth-token",
    "proxy-authorization",
})


def _redact_headers(headers: dict) -> dict:
    """Strip sensitive headers, replacing values with a redaction marker."""
    return {
        k: "[REDACTED]" if k.lower() in _SENSITIVE_HEADERS else v
        for k, v in headers.items()
    }


def _is_llm_traffic(url: str, request_body: str | None = None) -> bool:
    """Check if a URL + body looks like LLM API traffic."""
    if any(frag in url for frag in _LLM_URL_FRAGMENTS):
        return True
    # Check for MCP (JSON-RPC) in request body
    if request_body:
        try:
            data = json.loads(request_body)
            if isinstance(data, dict) and data.get("jsonrpc") == "2.0":
                return True
        except (json.JSONDecodeError, ValueError):
            pass
    return False


class ChatmapAddon:
    """mitmproxy addon that captures LLM API conversations to SQLite."""

    def __init__(
        self,
        db_path: str | None = None,
        session_name: str | None = None,
        max_db_size_mb: int | None = None,
        custom_patterns_path: str | None = None,
    ):
        """Initialize the addon with database and session.

        Args:
            db_path: Path to SQLite database file. Defaults to ~/.chatmap/chatmap.db.
            session_name: Human-readable name for this capture session.
            max_db_size_mb: If set, log warning to stderr when DB exceeds this size (MB).
            custom_patterns_path: Optional path to YAML custom patterns file.
        """
        from chatmap.ca import ca_exists

        if not ca_exists():
            print(
                "\u26a0 mitmproxy CA not found. HTTPS interception may fail. "
                "Run `chatmap setup-ca` to configure.",
                file=sys.stderr,
            )

        self.conn = get_db(db_path)
        init_db(self.conn)
        self.session_id = create_session(self.conn, name=session_name)
        self.tagger = AutoTagger(custom_patterns_path=custom_patterns_path)
        self._request_times: dict[str, float] = {}
        self._max_db_size_mb = max_db_size_mb
        self._message_count = 0

    def request(self, flow) -> None:
        """Record request start time for duration calculation."""
        self._request_times[flow.id] = time.time()

    def response(self, flow) -> None:
        """Process completed request/response pair if it looks like LLM traffic."""
        url = flow.request.pretty_url
        request_text = ""
        try:
            request_text = flow.request.get_text()
        except Exception:
            pass

        # Only process LLM traffic
        if not _is_llm_traffic(url, request_text):
            return

        response_text = ""
        try:
            response_text = flow.response.get_text()
        except Exception:
            pass

        # Detect provider
        provider = detect_provider(url, request_text)

        # Parse request and response
        req_parsed = parse_request(url, request_text, provider=provider)
        resp_parsed = parse_response(url, response_text, provider=provider)

        # Extract model from request or response
        model = req_parsed.get("model") or resp_parsed.get("model")

        # Get or create conversation
        conv_id = get_or_create_conversation(
            self.conn, self.session_id, url, model, provider
        )

        # Calculate duration
        duration_ms = None
        start_time = self._request_times.pop(flow.id, None)
        if start_time is not None:
            duration_ms = int((time.time() - start_time) * 1000)

        # Insert request message (redact sensitive auth headers)
        req_headers = dict(flow.request.headers) if hasattr(flow.request, "headers") and flow.request.headers else {}
        req_msg_id = insert_message(
            self.conn,
            conv_id,
            "request",
            method=flow.request.method,
            url=url,
            headers=_redact_headers(req_headers),
            body_raw=request_text,
            body_parsed=req_parsed,
            role=req_parsed.get("role"),
            content=req_parsed.get("content"),
            model=model,
        )

        # Insert response message (redact sensitive auth headers)
        resp_headers = dict(flow.response.headers) if hasattr(flow.response, "headers") and flow.response.headers else {}
        resp_msg_id = insert_message(
            self.conn,
            conv_id,
            "response",
            method=flow.request.method,
            url=url,
            status_code=flow.response.status_code,
            headers=_redact_headers(resp_headers),
            body_raw=response_text,
            body_parsed=resp_parsed,
            role=resp_parsed.get("role"),
            content=resp_parsed.get("content"),
            model=resp_parsed.get("model") or model,
            tokens_in=resp_parsed.get("tokens_in"),
            tokens_out=resp_parsed.get("tokens_out"),
            duration_ms=duration_ms,
        )

        # Auto-tag request content
        req_content = req_parsed.get("content", "")
        if req_content:
            for tag in self.tagger.scan(req_content):
                insert_tag(
                    self.conn,
                    req_msg_id,
                    tag["tag_type"],
                    tag["tag_value"],
                    pattern=tag.get("pattern"),
                    context=tag.get("context"),
                    confidence=tag.get("confidence", 1.0),
                )

        # Auto-tag response content
        resp_content = resp_parsed.get("content", "")
        if resp_content:
            for tag in self.tagger.scan(resp_content):
                insert_tag(
                    self.conn,
                    resp_msg_id,
                    tag["tag_type"],
                    tag["tag_value"],
                    pattern=tag.get("pattern"),
                    context=tag.get("context"),
                    confidence=tag.get("confidence", 1.0),
                )

        # Check DB size every 1000 messages
        self._message_count += 2  # request + response
        if self._max_db_size_mb is not None and self._message_count % 1000 < 2:
            db_bytes = get_db_size(self.conn)
            db_mb = db_bytes / (1024 * 1024)
            if db_mb > self._max_db_size_mb:
                print(
                    f"WARNING: Database size {db_mb:.1f} MB exceeds "
                    f"--max-db-size threshold of {self._max_db_size_mb} MB",
                    file=sys.stderr,
                )

    def done(self) -> None:
        """Clean up when proxy shuts down."""
        if hasattr(self, "conn") and self.conn:
            end_session(self.conn, self.session_id)
            self.conn.close()


def start_proxy(
    host: str = "127.0.0.1",
    port: int = 8080,
    db_path: str | None = None,
    session_name: str | None = None,
    max_db_size_mb: int | None = None,
    custom_patterns_path: str | None = None,
) -> None:
    """Launch mitmproxy with the ChatmapAddon.

    Args:
        host: Listen address. Default 127.0.0.1.
        port: Listen port. Default 8080.
        db_path: Path to SQLite database.
        session_name: Human-readable session name.
        max_db_size_mb: If set, warn when DB exceeds this size in MB.
        custom_patterns_path: Optional path to YAML custom patterns file.
    """
    try:
        from mitmproxy.options import Options
        from mitmproxy.tools.dump import DumpMaster
    except ImportError:
        raise RuntimeError(
            "mitmproxy is required for proxy mode. Install with: pip install mitmproxy"
        )

    addon = ChatmapAddon(
        db_path=db_path,
        session_name=session_name,
        max_db_size_mb=max_db_size_mb,
        custom_patterns_path=custom_patterns_path,
    )

    opts = Options(listen_host=host, listen_port=port)
    master = DumpMaster(opts)
    master.addons.add(addon)

    try:
        master.run()
    except KeyboardInterrupt:
        pass
    finally:
        addon.done()
        master.shutdown()
