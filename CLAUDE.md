# Chatmap

AI red team conversation mapper. Captures, indexes, and searches LLM interactions during security assessments.

## Architecture

- **CLI:** Click 8.1+ with Rich terminal output. Entry point: `chatmap.cli:cli`
- **Storage:** SQLite with FTS5 full-text search. Default: `~/.chatmap/chatmap.db`
- **Proxy:** mitmproxy addon intercepting LLM API calls (OpenAI, Anthropic, Ollama, MCP)
- **Tagger:** Regex-based auto-detection of credentials, file paths, errors, breadcrumbs, sensitive data
- **Parsers:** Per-provider extractors for structured request/response content
- **Export:** Markdown evidence blocks for assessment reports

## Key Conventions

- Follow existing patterns from ragdrag and blackrainbow (Click CLI, Pydantic v2, setuptools)
- All database operations go through `db.py` functions, not raw SQL in other modules
- Parsers never raise on malformed input — return empty dicts
- Tagger patterns use per-pattern flags (some case-sensitive, some not)
- Lazy imports in CLI for proxy/exporter/importer to avoid heavy dependency loading on help/version

## Testing

```bash
python3 -m pytest tests/ -v
```

Tests use real SQLite databases via `tmp_path` fixture (no mocking the DB).
Mock mitmproxy flows for proxy tests.
Sample API payloads in `tests/conftest.py`.

## Repo

- GitLab: zero-lab-ai (private, development)
- GitHub: McKern3l/chatmap (public release)
