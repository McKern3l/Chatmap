# Changelog

All notable changes to Chatmap will be documented in this file.

## [0.8.0] - 2026-04-05

Harden: security re-audit, polish fixes, performance baseline, README overhaul.

### Security Re-Audit (Ashina)
Full audit of v0.3.0-v0.7.0 code. 0 CRITICAL, 0 HIGH, 3 MEDIUM, 4 LOW, 3 INFO.
- Confirmed: parameterized SQL everywhere, yaml.safe_load consistent, no shell=True/eval/exec
- Confirmed: header redaction, credential redaction, DB permissions all working
- Key findings: custom regex ReDoS risk (MEDIUM), FTS5 query exposure (MEDIUM), YAML injection in fallback config writer (LOW)

### Fixed
- **Tags display dedup** — `chatmap tags` now groups identical values with count instead of repeating (Forge)
- **CSV --no-content flag** — `chatmap export -f csv --no-content` omits message content column for lightweight tag-only exports (Forge)
- **url_credentials regex** — tightened to prevent matching across newlines and markdown boundaries, host capped at 200 chars (Forge)
- **Export file permissions** — exported evidence files now created with 0600 permissions, matching the database permission model (Ashina finding #9)

### Added
- **Performance tests** — 10K message benchmark for search/tags/stats/export, marked `@pytest.mark.slow`, all under 5 seconds (Forge)
- **.mcp.json.example** — drop-in Claude Code integration config (Forge)
- **README overhaul** — 18 commands documented, new sections for correlation, timeline, threading, suppression, MCP, CA setup, session management (Loreth)
- 20 new tests (497 → 517)

## [0.7.0] - 2026-04-05

Operate: conversation threading, tag suppression, provider stats, bulk export, proxy CA management.

### Added

- **Conversation threading** — `auto_thread_conversations()` groups conversations to same endpoint within time window (default 5 min) under a shared thread_id. `chatmap threads <session_id>` shows grouped threads with counts. `chatmap list` shows thread column.
  - Design decisions (Forge): UUID-based thread_id in conversations table (nullable). Migration helper adds column to existing DBs. Window-based heuristic chosen over strict conversation chaining because LLM API calls are often fire-and-forget without explicit session IDs.

- **Tag suppression rules** — config-based ignore list. Three rule kinds: `value` (exact match), `type` (entire category), `pattern` (label name). `chatmap suppress list|add|remove` commands. Rules persist in ~/.chatmap/config.yaml.
  - Design decisions (Forge): suppression checked after regex match but before result append — zero wasted tagging work. save_config() writes YAML back to disk for rule persistence. Rules loaded from config at AutoTagger init time.

- **Provider stats** — `get_provider_stats()` aggregates tokens_in/tokens_out by provider and model. `chatmap stats --session <id>` for per-session view. Provider Usage section added to stats output.

- **Bulk session export** — `chatmap export --session <id>` exports all conversations in a session. Works with markdown, JSON, CSV formats. conversation_ids argument now optional when --session is used.

- **Proxy CA management** — `chatmap setup-ca` detects platform (macOS/Linux/Windows), offers auto-install of mitmproxy CA cert, falls back to manual instructions. Proxy startup warns to stderr when CA cert is missing (non-blocking).
  - Design decisions (Oniwa): non-blocking warning chosen over hard failure — operators may intentionally intercept HTTP-only traffic. setup_ca() is interactive (confirmation prompt) because installing system CA certs is a security-sensitive action that deserves user awareness.

- 72 new tests (425 → 497). 18 commands total.

## [0.6.0] - 2026-04-05

Reach: Claude Code import, cross-session tag correlation, timeline view.

### Added

- **Claude Code log import** — native import of CC session JSONL files (`~/.claude/projects/<dir>/<session>.jsonl`). Auto-detects CC format. Extracts user + assistant messages, tool_use blocks as `[tool_use: Bash] command`, tool_result blocks, skips thinking/progress/system lines. Model captured from first assistant message. `chatmap import --format claude-code` or auto-detect.
  - Design decisions (Forge): reverse-engineered CC session format from ~/.claude/. Content blocks are heterogeneous (string or array of text/tool_use/tool_result/thinking) — parser handles all variants. tool_use blocks are high-value for tagging (contain commands, file paths, code) so they're rendered as readable text, not skipped. Thinking blocks skipped to avoid noise.

- **Tag correlation** — `chatmap correlate` finds tag values appearing across multiple sessions. `--min N` sets threshold, `--type` filters, `--value` drills into one value showing all sessions with context.
  - Design decisions (Prism): SQL uses GROUP BY tag_value with HAVING COUNT(DISTINCT session_id) to find cross-session patterns. Session IDs returned as comma-separated string for display simplicity.

- **Timeline view** — `chatmap timeline` shows first_seen/last_seen/occurrence_count per tag value. `--session N` switches to chronological per-session feed. `--since YYYY-MM-DD` date filter. `--type` filter.
  - Design decisions (Prism): global view aggregates across sessions for trend analysis. Per-session view is chronological for incident reconstruction. Both use the same underlying tag + message + conversation + session join chain.

- 60 new tests (368 → 425). 14 commands total.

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
