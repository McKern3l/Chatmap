# Changelog

All notable changes to Chatmap will be documented in this file.

## [0.1.0] - 2026-04-04

Initial release.

### Added

- **Proxy interception** — mitmproxy addon capturing OpenAI, Anthropic, Ollama, and MCP API traffic in real-time
- **Auto-tagging engine** — 55 regex patterns across 5 categories (credential, file_path, error, breadcrumb, service) with per-pattern case sensitivity
- **Provider parsers** — Structured extraction for OpenAI, Anthropic, Ollama, and MCP JSON-RPC, with defensive parsing (never raises on malformed input)
- **SQLite + FTS5 storage** — Full-text search across all captured messages, WAL journaling, indexed lookups by session/provider/tag type
- **8 CLI commands** — `proxy`, `import`, `search`, `list`, `show`, `tags`, `export`, `stats`
- **File import** — JSONL, JSON, and ChatGPT export format auto-detection
- **Markdown exporter** — Evidence blocks with conversation metadata, tag summaries, and inline annotations for assessment reports
- **242 tests** across 8 modules — real SQLite databases, mocked mitmproxy flows, sample API payloads
