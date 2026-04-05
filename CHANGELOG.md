# Changelog

All notable changes to Chatmap will be documented in this file.

## [0.5.0] - 2026-04-05

Session management, config file, MCP server, integration tests.

### Added

- **Session management** — `chatmap sessions` command group: list, archive, delete (cascade), rename. Archive hides sessions from default list without deleting data.
- **Config file** — `~/.chatmap/config.yaml` for persistent defaults (db_path, proxy host/port/max_db_size, patterns path). Priority: CLI flag > env var > config > built-in. New `--config` global flag. Graceful without PyYAML.
- **MCP server** — `chatmap mcp` starts a JSON-RPC 2.0 server over stdio exposing 6 tools: chatmap_search, chatmap_tags, chatmap_stats, chatmap_sessions, chatmap_show, chatmap_diff. Drop-in Claude Code integration via .mcp.json.
- **Integration tests** — full pipeline tests (capture → tag → search → export) and cross-session import → diff pipeline
- **Dogfood script** — `scripts/dogfood_ollama.sh` with curl examples for real Ollama traffic through proxy
- 45 new tests (323 → 368)

## [0.4.0] - 2026-04-05

New features: session diffing, multi-format export, custom tagger patterns, DB size awareness.

### Added

- **Session diffing** — `chatmap diff <session_a> <session_b>` compares tag profiles across capture sessions with Rich table output and summary
- **JSON export** — `chatmap export -f json` outputs structured JSON with conversations, messages, and tags
- **CSV export** — `chatmap export -f csv` outputs flat CSV (conversation_id, message_id, direction, role, content, tag_type, tag_value, pattern, confidence)
- **Custom tagger patterns** — load additional detection patterns from YAML via `--patterns` flag, `CHATMAP_PATTERNS` env var, or `~/.chatmap/patterns.yaml` auto-detection. Graceful degradation without PyYAML.
- **DB size in stats** — `chatmap stats` now shows database file size with warning when over 500 MB
- **Proxy size limit** — `chatmap proxy --max-db-size 500` warns to stderr when DB exceeds threshold (checked every 1000 messages)
- 46 new tests (277 → 323)

## [0.3.0] - 2026-04-05

UX polish and generalized overlap suppression.

### Added

- FTS5 query error handling — catches OperationalError, displays user-friendly hint about special characters
- Import tag count — shows detected tags alongside message/conversation counts
- `_plural()` helper for correct singular/plural in all user-facing output
- Generalized overlap suppression — any tag inside a higher-priority tag's span is suppressed (replaces hardcoded email check)
- Priority system derived from TAG_PATTERNS iteration order (credential > file_path > error > breadcrumb > sensitive)

### Fixed

- "1 conversations" grammar throughout CLI
- Tags value column truncation — uses overflow=fold for readable JWTs and connection strings
- List endpoint column collapse on narrow terminals — min_width=20

## [0.2.0] - 2026-04-05

Security hardening and tagger precision from hivemind audit + dogfood session.

### Added

- Header redaction — `Authorization`, `x-api-key`, and other auth headers are replaced with `[REDACTED]` before database storage
- Restrictive file permissions — database directory `0700`, database file `0600`
- Credential redaction in tag values — passwords in `connection_string` and `url_credentials` tags are stripped, preserving scheme/user/host/port context
- Overlap suppression — email tags inside connection strings and URL credentials are suppressed to prevent false positives
- Dogfood test dataset (`tests/sample_dogfood.jsonl`) — 32 messages across all provider types

### Fixed

- `export --tag-type` crash (wrong kwarg name passed to `export_multiple`)
- Markdown code fence breakout — exporter now uses 4-backtick fences to prevent LLM responses containing ``` from injecting into reports
- `sql_object` false positives — regex now requires preceding SQL verb or quoting context
- `phone` false positives — regex now requires separators (dashes, dots, parens) to reject bare 10-digit numbers
- `email` false positives inside connection strings and URL credentials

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
