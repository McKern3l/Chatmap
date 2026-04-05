<h1 align="center">Chatmap</h1>

<p align="center">
<a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+"></a>
<a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
<a href="#"><img src="https://img.shields.io/badge/version-0.7.0-orange.svg" alt="Version"></a>
</p>

<p align="center">
AI red team conversation mapper
</p>

---

## What is Chatmap?

Chatmap is a transparent HTTP proxy and analysis toolkit for capturing, indexing, and searching LLM interactions during security assessments. It intercepts API traffic to OpenAI, Anthropic, Ollama, and MCP endpoints, auto-detects sensitive data (credentials, file paths, errors, network breadcrumbs), and stores everything in a searchable SQLite database with full-text search. When the assessment is done, export markdown evidence blocks for your report.

55 built-in detection patterns across 5 tag categories, extensible via YAML. 323 tests. Zero external database dependencies.

## Installation

```bash
git clone https://github.com/McKern3l/chatmap.git
cd chatmap
pip install -e .
```

Requires Python 3.10+ and [mitmproxy](https://mitmproxy.org/) 10.0+.

## Quick Start

Start intercepting LLM traffic in three steps:

```bash
# 1. Start the proxy
chatmap proxy --port 8888 --session "pentest-2026-04-05"

# 2. Point your LLM client at the proxy
#    export HTTPS_PROXY=http://127.0.0.1:8888

# 3. Search for leaked credentials
chatmap search "api_key" --tag-type credential
```

Or import existing conversation logs:

```bash
# Import JSONL, JSON, or ChatGPT exports
chatmap import ~/Downloads/conversations.jsonl --session "external"

# See what got tagged
chatmap tags --type credential
```

That's it. No config files, no external databases. SQLite + FTS5 handles everything.

## Commands

| Command | Description |
|---------|-------------|
| `proxy` | Start mitmproxy intercepting LLM API traffic (`--max-db-size` for capture limits) |
| `import` | Load conversation logs from JSONL, JSON, or ChatGPT export files |
| `search` | Full-text search across all captured messages (with tag/provider filters) |
| `list` | Show all captured conversations with metadata |
| `show` | Display a single conversation with messages and detected tags |
| `tags` | List all auto-detected sensitive patterns (filterable by type) |
| `export` | Export evidence as markdown, JSON, or CSV (`-f json\|csv\|markdown`) |
| `diff` | Compare tag profiles across two capture sessions |
| `stats` | Summary dashboard with database size and tag breakdown |
| `sessions` | Manage capture sessions — list, archive, delete, rename |
| `mcp` | Start MCP server (JSON-RPC over stdio) for Claude Code integration |

## Supported Providers

Chatmap auto-detects and parses structured content from:

| Provider | Detection | Parsed Fields |
|----------|-----------|---------------|
| **OpenAI** | `/v1/chat/completions` | Messages, model, usage tokens, finish reason |
| **Anthropic** | `/v1/messages` | Messages, model, usage tokens, stop reason |
| **Ollama** | `/api/generate`, `/api/chat` | Messages, model, context length |
| **MCP** | JSON-RPC method calls | Method, params, results |

## Auto-Tagging

The tagger scans every intercepted message for security-relevant patterns:

| Category | Patterns | Detects |
|----------|----------|---------|
| **Credential** | 20 | API keys (OpenAI, Anthropic, AWS, GitHub, GitLab, GCP, Slack), JWTs, bearer tokens, NTLM/NetNTLMv2 hashes, private keys, connection strings, password assignments |
| **File Path** | 7 | `/etc/*` configs, home directories, dotfiles, Windows paths, path traversal, temp files |
| **Error** | 14 | Python tracebacks, SQL errors, HTTP 401/403, stack traces (Java, .NET, Go, Node.js) |
| **Breadcrumb** | 10 | URLs, IPv4/IPv6, CIDR ranges, MAC addresses, email addresses, domain names |
| **Sensitive** | 4 | PII patterns, internal hostnames, service discovery indicators |

All patterns are tuned for precision: case-sensitive where it matters (API key prefixes), case-insensitive where it helps (error messages). Ordering prevents greedy shorter patterns from shadowing specific ones (e.g., Anthropic `sk-ant-` before generic `sk-`).

## Architecture

```
chatmap/
├── cli.py       # Click CLI — 8 commands, lazy imports for fast startup
├── proxy.py     # mitmproxy addon — intercepts LLM traffic by URL pattern
├── parsers.py   # Per-provider request/response extractors (never raise)
├── tagger.py    # 55-pattern regex engine across 5 categories
├── db.py        # SQLite + FTS5 — all DB ops centralized here
├── exporter.py  # Markdown evidence block generator with inline tags
├── importer.py  # JSONL / JSON / ChatGPT format auto-detection
└── models.py    # Pydantic v2 data models
```

**Storage:** SQLite with FTS5 full-text search and WAL journaling. Default location: `~/.chatmap/chatmap.db`. Override with `--db` flag or `CHATMAP_DB` env var.

**Design principles:**
- Parsers never raise on malformed input — return empty dicts and continue
- Lazy imports in CLI keep `chatmap --help` fast even with mitmproxy installed
- All database operations go through `db.py` — no raw SQL in other modules
- Pydantic v2 models for all data structures

**Credential hygiene:** Chatmap detects credentials but doesn't hoard them:

| Layer | What's redacted | Where |
|-------|----------------|-------|
| **Proxy headers** | `Authorization`, `x-api-key`, `api-key`, `x-auth-token`, `proxy-authorization` | Replaced with `[REDACTED]` before DB storage |
| **Tag values** | Passwords in `connection_string` and `url_credentials` patterns | `redis://user:[REDACTED]@host:6379` — preserves scheme/user/host/port |
| **File permissions** | Database directory `0700`, database file `0600` | Owner-only access on multi-user systems |

## Database Schema

```
sessions ──┐
            ├── conversations ──┐
            │                   ├── messages ──── tags
            │                   │        │
            │                   │        └── messages_fts (FTS5)
```

| Table | Purpose |
|-------|---------|
| `sessions` | Proxy capture runs (name, timestamps, metadata) |
| `conversations` | Grouped API exchanges (endpoint, provider, model) |
| `messages` | Request/response pairs (headers, body, parsed content, role, tokens) |
| `tags` | Auto-detected findings (type, value, pattern, confidence) |
| `messages_fts` | FTS5 virtual table for full-text search on content + raw body |

## Testing

```bash
python3 -m pytest tests/ -v
```

368 tests across 11 modules. Tests use real SQLite databases via `tmp_path` (no DB mocking). Mitmproxy flows are mocked. Sample API payloads in `tests/conftest.py`.

## Examples

```bash
# Start proxy on custom port with named session
chatmap proxy --host 0.0.0.0 --port 9090 --session "engagement-alpha"

# Start proxy with DB size limit (warns at 500MB)
chatmap proxy --port 8888 --session "big-target" --max-db-size 500

# Search for leaked AWS keys
chatmap search "AKIA" --tag-type credential

# List all Anthropic conversations
chatmap list --provider anthropic

# Show conversation 42 with all messages and tag annotations
chatmap show 42

# Export evidence as markdown, JSON, or CSV
chatmap export 42 55 67 --tag-type credential -o evidence.md
chatmap export 42 -f json -o findings.json
chatmap export 42 -f csv -o findings.csv

# Compare two sessions
chatmap diff 1 2

# Import with custom detection patterns
chatmap import ~/Downloads/chatgpt-export.json --session "review" --patterns my-patterns.yaml

# View assessment stats (includes DB size)
chatmap stats
```

## Custom Patterns

Add your own detection patterns via YAML:

```yaml
# ~/.chatmap/patterns.yaml (auto-loaded) or pass via --patterns flag
patterns:
  credential:
    - pattern: "MYCOMPANY_KEY_[A-Z0-9]{32}"
      label: "mycompany_api_key"
      case_sensitive: true
  breadcrumb:
    - pattern: "internal-[a-z]+-\\d+\\.mycompany\\.com"
      label: "internal_host"
```

Install PyYAML for custom pattern support: `pip install chatmap[custom]`

## Disclaimer

**Chatmap is intended for authorized security testing and research only.**

Intercepting network traffic requires appropriate authorization. Use of this tool against systems or networks without explicit permission is illegal and unethical. The author is not responsible for misuse.

## License

MIT - See [LICENSE](LICENSE) for details.

## Author

**pitl0rd** / [github.com/McKern3l](https://github.com/McKern3l)

---

*"Every LLM conversation is a potential evidence trail. Chatmap makes sure you never lose one."*
