# Integration Seams

> Chatmap ships standalone. These are the documented integration points for future tools.

## BlackRainbow Bridge (planned v1.1.0+)

**Direction:** BR scan findings → chatmap import

**Chatmap's side of the contract:**
- Import endpoint: `chatmap import --format blackrainbow <findings.jsonl>`
- Expected fields per line: `role`, `content`, `model`, `provider` (minimum)
- Extended fields chatmap will use if present: `timestamp`, `session_name`, `tags` (pre-tagged findings skip the tagger)
- Pre-tagged findings format: `{"tags": [{"tag_type": "credential", "tag_value": "...", "pattern": "..."}]}`

**BR's side of the contract (to be defined):**
- `br scan --export chatmap` or `br scan --pipe chatmap`
- Output format: one JSONL line per finding/interaction
- Must include: phase, technique ID, raw LLM exchange, severity

**Contract test requirements:**
- Shared test fixture (JSONL file) lives in both repos
- Chatmap tests: import fixture, verify messages + tags created correctly
- BR tests: export fixture, verify output matches expected format
- Either side changing format breaks the other side's tests

**Open questions:**
- Is a BR finding a chatmap "message" or a new entity type?
- Should BR tag findings itself, or let chatmap's tagger run?
- Shared session identity — does BR create the chatmap session, or does chatmap?

## MCP Server

**Status:** Shipped (v0.5.0+). 6 tools over JSON-RPC stdio.

**Integration point:** Any MCP client (Claude Code, other AI tools) can query chatmap's database.

**Contract:** `.mcp.json.example` in repo root. Tools: `chatmap_search`, `chatmap_tags`, `chatmap_stats`, `chatmap_sessions`, `chatmap_show`, `chatmap_diff`.

## Claude Code Log Import

**Status:** Shipped (v0.6.0+). Auto-detects CC session JSONL format.

**Integration point:** `chatmap import ~/.claude/projects/<dir>/<session>.jsonl`

**Format dependency:** CC session JSONL with `type` field (`user`/`assistant`/`progress`/`system`), `message.role`, `message.content` (string or content block array), `sessionId`, `uuid`, `timestamp`. If CC changes this format, the `_is_claude_code_line()` detector and `_import_claude_code()` parser need updating.

## Custom Patterns (YAML)

**Status:** Shipped (v0.4.0+).

**Integration point:** Any tool can generate a patterns YAML that chatmap loads at runtime.

**Contract:** `~/.chatmap/patterns.yaml` or `--patterns` flag. Format documented in README.

## Config File

**Status:** Shipped (v0.5.0+).

**Integration point:** `~/.chatmap/config.yaml` — shared config for all chatmap features including suppression rules.

---

*Document the seams now so future integration doesn't reverse-engineer intentions.*
