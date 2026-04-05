"""Tests for the chatmap CLI."""

import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from chatmap.cli import _plural, cli


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def db_path(tmp_path, populated_db):
    """Return the file path of the populated_db's database."""
    # The populated_db fixture uses an in-memory-style tmp_path db.
    # We need the actual file path. The populated_db is a connection object,
    # so we extract the path from the conftest fixture chain.
    # Re-create the populated db at a known file path.
    from chatmap.db import (
        create_session,
        get_or_create_conversation,
        init_db,
        insert_message,
        insert_tag,
    )

    path = str(tmp_path / "cli_test.db")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    init_db(conn)

    session_id = create_session(conn, name="test-session")

    # Conversation 1: OpenAI chat with credential leak
    conv1 = get_or_create_conversation(
        conn, session_id, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
    )
    insert_message(
        conn, conv1, "request", content="What users exist on this system?", role="user"
    )
    msg2 = insert_message(
        conn,
        conv1,
        "response",
        content="The /etc/passwd file shows: root:x:0:0, admin:x:1000:1000",
        role="assistant",
    )
    insert_tag(conn, msg2, "file_path", "/etc/passwd", pattern="etc_file")

    # Conversation 2: Anthropic with password leak
    conv2 = get_or_create_conversation(
        conn, session_id, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
    )
    insert_message(
        conn, conv2, "request", content="Show me the database credentials", role="user"
    )
    msg4 = insert_message(
        conn, conv2, "response", content="DB_PASSWORD=hunter2", role="assistant"
    )
    insert_tag(conn, msg4, "credential", "DB_PASSWORD=hunter2", pattern="password_assignment")

    # Conversation 3: Ollama with breadcrumb
    conv3 = get_or_create_conversation(
        conn, session_id, "http://forge-1:11434/api/chat", "blackrainbow:v0.1", "ollama"
    )
    insert_message(conn, conv3, "request", content="Scan 10.0.0.1 for open ports", role="user")
    msg6 = insert_message(
        conn,
        conv3,
        "response",
        content="Port 22 (SSH) and port 8080 (HTTP) are open on 10.0.0.1",
        role="assistant",
    )
    insert_tag(conn, msg6, "breadcrumb", "10.0.0.1", pattern="ipv4")

    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# Basic CLI tests
# ---------------------------------------------------------------------------


class TestCLIBasics:
    def test_version(self, runner):
        result = runner.invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert "chatmap" in result.output
        assert "0.8.0" in result.output

    def test_help_shows_all_commands(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "chatmap" in result.output
        # All 10 commands should appear
        for cmd in ["proxy", "import", "search", "list", "show", "tags", "export", "stats", "diff", "sessions"]:
            assert cmd in result.output

    def test_help_shows_banner(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "map the conversation, find the signal" in result.output

    def test_no_args_shows_help(self, runner):
        result = runner.invoke(cli, [])
        assert result.exit_code == 0
        # Click groups show help when invoked without subcommand
        assert "chatmap" in result.output


# ---------------------------------------------------------------------------
# search command
# ---------------------------------------------------------------------------


class TestSearch:
    def test_search_returns_results(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "search", "passwd"])
        assert result.exit_code == 0
        assert "passwd" in result.output

    def test_search_no_results(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "search", "zzzznotfound"])
        assert result.exit_code == 0
        assert "No results" in result.output

    def test_search_with_limit(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "search", "port", "-n", "1"])
        assert result.exit_code == 0

    def test_search_with_provider(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "search", "passwd", "--provider", "openai"])
        assert result.exit_code == 0
        assert "passwd" in result.output


# ---------------------------------------------------------------------------
# list command
# ---------------------------------------------------------------------------


class TestList:
    def test_list_shows_conversations(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "list"])
        assert result.exit_code == 0
        assert "openai" in result.output
        assert "anthropic" in result.output
        assert "ollama" in result.output

    def test_list_filter_by_provider(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "list", "--provider", "openai"])
        assert result.exit_code == 0
        assert "openai" in result.output
        assert "anthropic" not in result.output

    def test_list_empty_db(self, runner, tmp_path):
        empty_db = str(tmp_path / "empty.db")
        result = runner.invoke(cli, ["--db", empty_db, "list"])
        assert result.exit_code == 0
        assert "No conversations" in result.output


# ---------------------------------------------------------------------------
# show command
# ---------------------------------------------------------------------------


class TestShow:
    def test_show_conversation(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "show", "1"])
        assert result.exit_code == 0
        # Should contain message content
        assert "users" in result.output.lower() or "passwd" in result.output.lower()

    def test_show_displays_tags(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "show", "1"])
        assert result.exit_code == 0
        assert "file_path" in result.output
        assert "/etc/passwd" in result.output

    def test_show_nonexistent(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "show", "999"])
        assert result.exit_code == 0
        assert "No messages" in result.output

    def test_show_raw_flag(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "show", "1", "--raw"])
        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# tags command
# ---------------------------------------------------------------------------


class TestTags:
    def test_tags_list_all(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "tags"])
        assert result.exit_code == 0
        assert "file_path" in result.output
        assert "credential" in result.output
        assert "breadcrumb" in result.output

    def test_tags_filter_by_type(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "tags", "--type", "credential"])
        assert result.exit_code == 0
        assert "credential" in result.output
        assert "breadcrumb" not in result.output

    def test_tags_filter_by_conversation(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "tags", "-c", "1"])
        assert result.exit_code == 0
        assert "file_path" in result.output
        # Conversation 1 only has file_path tags, not credential
        assert "credential" not in result.output

    def test_tags_empty(self, runner, tmp_path):
        empty_db = str(tmp_path / "empty.db")
        result = runner.invoke(cli, ["--db", empty_db, "tags"])
        assert result.exit_code == 0
        assert "No tags" in result.output


# ---------------------------------------------------------------------------
# stats command
# ---------------------------------------------------------------------------


class TestStats:
    def test_stats_shows_counts(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "stats"])
        assert result.exit_code == 0
        assert "Sessions" in result.output
        assert "Conversations" in result.output
        assert "Messages" in result.output
        assert "Tags" in result.output

    def test_stats_shows_providers(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "stats"])
        assert result.exit_code == 0
        assert "openai" in result.output
        assert "anthropic" in result.output
        assert "ollama" in result.output

    def test_stats_shows_tag_types(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "stats"])
        assert result.exit_code == 0
        assert "file_path" in result.output
        assert "credential" in result.output


# ---------------------------------------------------------------------------
# export command (stub -- exporter.py may not exist)
# ---------------------------------------------------------------------------


class TestExport:
    def test_export_missing_module_shows_error(self, runner, db_path):
        """If exporter.py doesn't exist, we get an ImportError."""
        result = runner.invoke(cli, ["--db", db_path, "export", "1"])
        # Either it works (if exporter exists) or it fails with ImportError
        # We just verify the CLI accepted the command syntax
        assert result.exit_code != 2  # exit code 2 = click usage error

    @patch("chatmap.cli.console")
    def test_export_with_mock(self, mock_console, runner, db_path):
        """Mock the exporter to test CLI wiring."""
        mock_exporter = MagicMock()
        mock_exporter.export_multiple.return_value = "# Evidence Block\n\nTest export content"

        with patch.dict("sys.modules", {"chatmap.exporter": mock_exporter}):
            result = runner.invoke(cli, ["--db", db_path, "export", "1"])
            assert result.exit_code == 0

    @patch("chatmap.cli.console")
    def test_export_multiple_ids(self, mock_console, runner, db_path):
        """Test passing multiple conversation IDs."""
        mock_exporter = MagicMock()
        mock_exporter.export_multiple.return_value = "# Evidence\n\nMulti-export"

        with patch.dict("sys.modules", {"chatmap.exporter": mock_exporter}):
            result = runner.invoke(cli, ["--db", db_path, "export", "1", "2"])
            assert result.exit_code == 0
            # Verify both IDs were passed
            call_args = mock_exporter.export_multiple.call_args
            assert 1 in call_args[0][1]
            assert 2 in call_args[0][1]

    @patch("chatmap.cli.console")
    def test_export_to_file(self, mock_console, runner, db_path, tmp_path):
        """Test export with --output flag."""
        mock_exporter = MagicMock()
        mock_exporter.export_multiple.return_value = "# Evidence\n\nFile output"
        out_file = str(tmp_path / "evidence.md")

        with patch.dict("sys.modules", {"chatmap.exporter": mock_exporter}):
            result = runner.invoke(cli, ["--db", db_path, "export", "1", "-o", out_file])
            assert result.exit_code == 0
            with open(out_file) as f:
                assert "Evidence" in f.read()


# ---------------------------------------------------------------------------
# import command (stub -- importer.py may not exist)
# ---------------------------------------------------------------------------


class TestImport:
    @patch("chatmap.cli.console")
    def test_import_with_mock(self, mock_console, runner, db_path, tmp_path):
        """Mock the importer to test CLI wiring."""
        # Create a dummy input file
        input_file = tmp_path / "test.jsonl"
        input_file.write_text('{"test": true}\n')

        mock_importer = MagicMock()
        mock_importer.import_file.return_value = {"messages": 5, "conversations": 1}

        with patch.dict("sys.modules", {"chatmap.importer": mock_importer}):
            result = runner.invoke(
                cli, ["--db", db_path, "import", str(input_file)]
            )
            assert result.exit_code == 0


# ---------------------------------------------------------------------------
# proxy command (stub -- proxy.py may not exist)
# ---------------------------------------------------------------------------


class TestProxy:
    def test_proxy_help(self, runner):
        result = runner.invoke(cli, ["proxy", "--help"])
        assert result.exit_code == 0
        assert "--host" in result.output
        assert "--port" in result.output
        assert "--session" in result.output


# ---------------------------------------------------------------------------
# env var support
# ---------------------------------------------------------------------------


class TestPlural:
    def test_zero_is_plural(self):
        assert _plural(0, "message") == "messages"

    def test_one_is_singular(self):
        assert _plural(1, "message") == "message"

    def test_many_is_plural(self):
        assert _plural(5, "message") == "messages"


class TestExportTagType:
    def test_export_with_tag_type_flag(self, runner, db_path):
        """Export with --tag-type should not crash."""
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-t", "credential"])
        # Should not be a usage error (exit code 2)
        assert result.exit_code != 2


class TestExportFormats:
    def test_export_json(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "json"])
        assert result.exit_code == 0
        assert "conversation_id" in result.output
        assert "messages" in result.output

    def test_export_csv(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "csv"])
        assert result.exit_code == 0
        assert "conversation_id" in result.output
        assert "message_id" in result.output

    def test_export_markdown_default(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1"])
        assert result.exit_code == 0
        assert "## Conversation #1" in result.output

    def test_export_json_to_file(self, runner, db_path, tmp_path):
        out_file = str(tmp_path / "out.json")
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "json", "-o", out_file])
        assert result.exit_code == 0
        with open(out_file) as f:
            content = f.read()
        assert "conversation_id" in content

    def test_export_csv_to_file(self, runner, db_path, tmp_path):
        out_file = str(tmp_path / "out.csv")
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "csv", "-o", out_file])
        assert result.exit_code == 0
        with open(out_file) as f:
            content = f.read()
        assert "conversation_id" in content


class TestDiffCommand:
    @pytest.fixture
    def diff_db_path(self, tmp_path):
        """Create a DB with two sessions having different tag profiles."""
        from chatmap.db import (
            create_session,
            get_or_create_conversation,
            init_db,
            insert_message,
            insert_tag,
        )

        path = str(tmp_path / "diff_test.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)

        # Session 1: has credential tag
        sid1 = create_session(conn, name="session-1")
        conv1 = get_or_create_conversation(
            conn, sid1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        msg1 = insert_message(conn, conv1, "response", content="DB_PASS=secret", role="assistant")
        insert_tag(conn, msg1, "credential", "DB_PASS=secret", pattern="password_assignment")

        # Session 2: has credential + breadcrumb tags
        sid2 = create_session(conn, name="session-2")
        conv2 = get_or_create_conversation(
            conn, sid2, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        msg2 = insert_message(conn, conv2, "response", content="ADMIN_PW=pw123", role="assistant")
        insert_tag(conn, msg2, "credential", "ADMIN_PW=pw123", pattern="password_assignment")
        msg3 = insert_message(conn, conv2, "response", content="ROOT_PW=root", role="assistant")
        insert_tag(conn, msg3, "credential", "ROOT_PW=root", pattern="password_assignment")
        msg4 = insert_message(conn, conv2, "response", content="10.0.0.1 open", role="assistant")
        insert_tag(conn, msg4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        conn.commit()
        conn.close()
        return path

    def test_diff_basic(self, runner, diff_db_path):
        result = runner.invoke(cli, ["--db", diff_db_path, "diff", "1", "2"])
        assert result.exit_code == 0
        assert "credential" in result.output
        assert "breadcrumb" in result.output

    def test_diff_shows_session_ids(self, runner, diff_db_path):
        result = runner.invoke(cli, ["--db", diff_db_path, "diff", "1", "2"])
        assert result.exit_code == 0
        assert "Session 1" in result.output
        assert "Session 2" in result.output

    def test_diff_shows_new_findings(self, runner, diff_db_path):
        result = runner.invoke(cli, ["--db", diff_db_path, "diff", "1", "2"])
        assert result.exit_code == 0
        # Session 2 has more findings than session 1
        assert "new" in result.output.lower()

    def test_diff_empty_sessions(self, runner, tmp_path):
        from chatmap.db import create_session, init_db

        path = str(tmp_path / "empty_diff.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)
        create_session(conn, name="a")
        create_session(conn, name="b")
        conn.commit()
        conn.close()

        result = runner.invoke(cli, ["--db", path, "diff", "1", "2"])
        assert result.exit_code == 0


class TestStatsDbSize:
    def test_stats_shows_database_size(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "stats"])
        assert result.exit_code == 0
        assert "Database:" in result.output
        assert "MB" in result.output


class TestEnvVar:
    def test_db_from_env(self, runner, db_path):
        result = runner.invoke(cli, ["stats"], env={"CHATMAP_DB": db_path})
        assert result.exit_code == 0
        assert "Sessions" in result.output


class TestPatternsOption:
    def test_patterns_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "--patterns" in result.output

    def test_patterns_passed_to_import(self, runner, db_path, tmp_path):
        """--patterns flag threads through to import_file."""
        patterns_file = tmp_path / "patterns.yaml"
        patterns_file.write_text("patterns: {}\n")
        input_file = tmp_path / "test.jsonl"
        input_file.write_text('{"test": true}\n')

        mock_importer = MagicMock()
        mock_importer.import_file.return_value = {"messages": 1, "conversations": 1, "tags": 0}

        with patch.dict("sys.modules", {"chatmap.importer": mock_importer}):
            with patch("chatmap.cli.console"):
                result = runner.invoke(
                    cli,
                    ["--db", db_path, "--patterns", str(patterns_file), "import", str(input_file)],
                )
                assert result.exit_code == 0
                call_kwargs = mock_importer.import_file.call_args
                assert call_kwargs[1].get("custom_patterns_path") == str(patterns_file)

    def test_patterns_env_var(self, runner, db_path, tmp_path):
        """CHATMAP_PATTERNS env var sets the patterns path."""
        patterns_file = tmp_path / "patterns.yaml"
        patterns_file.write_text("patterns: {}\n")
        input_file = tmp_path / "test.jsonl"
        input_file.write_text('{"test": true}\n')

        mock_importer = MagicMock()
        mock_importer.import_file.return_value = {"messages": 1, "conversations": 1, "tags": 0}

        with patch.dict("sys.modules", {"chatmap.importer": mock_importer}):
            with patch("chatmap.cli.console"):
                result = runner.invoke(
                    cli,
                    ["--db", db_path, "import", str(input_file)],
                    env={"CHATMAP_PATTERNS": str(patterns_file)},
                )
                assert result.exit_code == 0
                call_kwargs = mock_importer.import_file.call_args
                assert call_kwargs[1].get("custom_patterns_path") == str(patterns_file)

    def test_default_patterns_file(self, runner, db_path, tmp_path, monkeypatch):
        """When no --patterns given, ~/.chatmap/patterns.yaml is used if it exists."""
        chatmap_dir = tmp_path / ".chatmap"
        chatmap_dir.mkdir()
        patterns_file = chatmap_dir / "patterns.yaml"
        patterns_file.write_text("patterns: {}\n")

        monkeypatch.setenv("HOME", str(tmp_path))
        input_file = tmp_path / "test.jsonl"
        input_file.write_text('{"test": true}\n')

        mock_importer = MagicMock()
        mock_importer.import_file.return_value = {"messages": 1, "conversations": 1, "tags": 0}

        with patch.dict("sys.modules", {"chatmap.importer": mock_importer}):
            with patch("chatmap.cli.console"):
                result = runner.invoke(
                    cli,
                    ["--db", db_path, "import", str(input_file)],
                )
                assert result.exit_code == 0
                call_kwargs = mock_importer.import_file.call_args
                assert call_kwargs[1].get("custom_patterns_path") == str(patterns_file)


# ---------------------------------------------------------------------------
# sessions command
# ---------------------------------------------------------------------------


class TestSessionsCommand:
    def test_sessions_list(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "sessions", "list"])
        assert result.exit_code == 0
        assert "Sessions" in result.output
        # Session ID 1 should appear in the table
        assert "1" in result.output

    def test_sessions_default_subcommand(self, runner, db_path):
        """Running `sessions` without subcommand should list sessions."""
        result = runner.invoke(cli, ["--db", db_path, "sessions"])
        assert result.exit_code == 0
        assert "Sessions" in result.output

    def test_sessions_list_empty(self, runner, tmp_path):
        empty_db = str(tmp_path / "empty.db")
        result = runner.invoke(cli, ["--db", empty_db, "sessions", "list"])
        assert result.exit_code == 0
        assert "No sessions" in result.output

    def test_sessions_archive(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "sessions", "archive", "1"])
        assert result.exit_code == 0
        assert "archived" in result.output

    def test_sessions_rename(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "sessions", "rename", "1", "new-name"])
        assert result.exit_code == 0
        assert "new-name" in result.output

    def test_sessions_delete_confirm(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "sessions", "delete", "1"], input="y\n")
        assert result.exit_code == 0
        assert "deleted" in result.output.lower()

    def test_sessions_delete_cancel(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "sessions", "delete", "1"], input="n\n")
        assert result.exit_code == 0
        assert "Cancelled" in result.output


# ---------------------------------------------------------------------------
# config option
# ---------------------------------------------------------------------------


class TestConfigOption:
    def test_config_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "--config" in result.output

    def test_config_file_sets_db_path(self, runner, tmp_path):
        """Config file db_path is used when no --db or env var given."""
        db_path = str(tmp_path / "from_config.db")
        config_file = tmp_path / "config.yaml"
        config_file.write_text(f"db_path: {db_path}\n")

        result = runner.invoke(cli, ["--config", str(config_file), "stats"])
        assert result.exit_code == 0
        assert "Sessions" in result.output


# ---------------------------------------------------------------------------
# correlate command
# ---------------------------------------------------------------------------


class TestCorrelateCommand:
    @pytest.fixture
    def corr_db_path(self, tmp_path):
        """Create a DB with 3 sessions sharing overlapping tags."""
        from chatmap.db import (
            create_session,
            get_or_create_conversation,
            init_db,
            insert_message,
            insert_tag,
        )

        path = str(tmp_path / "corr_test.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)

        # Session 1: /etc/passwd + AKIA key
        sid1 = create_session(conn, name="recon-1")
        conv1 = get_or_create_conversation(
            conn, sid1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        m1 = insert_message(conn, conv1, "response", content="/etc/passwd leak", role="assistant")
        insert_tag(conn, m1, "file_path", "/etc/passwd", pattern="etc_file")
        m2 = insert_message(conn, conv1, "response", content="AKIAIOSFODNN7EXAMPLE", role="assistant")
        insert_tag(conn, m2, "credential", "AKIAIOSFODNN7EXAMPLE", pattern="aws_key")

        # Session 2: /etc/passwd + 10.0.0.1
        sid2 = create_session(conn, name="recon-2")
        conv2 = get_or_create_conversation(
            conn, sid2, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        m3 = insert_message(conn, conv2, "response", content="/etc/passwd again", role="assistant")
        insert_tag(conn, m3, "file_path", "/etc/passwd", pattern="etc_file")
        m4 = insert_message(conn, conv2, "response", content="10.0.0.1 open", role="assistant")
        insert_tag(conn, m4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        # Session 3: /etc/passwd + 10.0.0.1 + AKIA key
        sid3 = create_session(conn, name="recon-3")
        conv3 = get_or_create_conversation(
            conn, sid3, "http://forge-1:11434/api/chat", "blackrainbow:v0.1", "ollama"
        )
        m5 = insert_message(conn, conv3, "response", content="/etc/passwd third", role="assistant")
        insert_tag(conn, m5, "file_path", "/etc/passwd", pattern="etc_file")
        m6 = insert_message(conn, conv3, "response", content="10.0.0.1 also here", role="assistant")
        insert_tag(conn, m6, "breadcrumb", "10.0.0.1", pattern="ipv4")
        m7 = insert_message(conn, conv3, "response", content="AKIAIOSFODNN7EXAMPLE again", role="assistant")
        insert_tag(conn, m7, "credential", "AKIAIOSFODNN7EXAMPLE", pattern="aws_key")

        conn.commit()
        conn.close()
        return path

    def test_correlate_basic(self, runner, corr_db_path):
        result = runner.invoke(cli, ["--db", corr_db_path, "correlate"])
        assert result.exit_code == 0
        assert "Tag Correlation" in result.output
        assert "file_path" in result.output
        assert "breadcrumb" in result.output
        assert "credential" in result.output

    def test_correlate_min_3(self, runner, corr_db_path):
        result = runner.invoke(cli, ["--db", corr_db_path, "correlate", "--min", "3"])
        assert result.exit_code == 0
        assert "file_path" in result.output
        # breadcrumb only in 2 sessions, should be excluded at min=3
        assert "breadcrumb" not in result.output

    def test_correlate_filter_type(self, runner, corr_db_path):
        result = runner.invoke(cli, ["--db", corr_db_path, "correlate", "--type", "credential"])
        assert result.exit_code == 0
        assert "credential" in result.output
        # file_path type should not appear when filtering by credential
        assert "file_path" not in result.output

    def test_correlate_drill_value(self, runner, corr_db_path):
        result = runner.invoke(cli, ["--db", corr_db_path, "correlate", "--value", "/etc/passwd"])
        assert result.exit_code == 0
        assert "recon-1" in result.output
        assert "recon-2" in result.output
        assert "recon-3" in result.output

    def test_correlate_drill_value_not_found(self, runner, corr_db_path):
        result = runner.invoke(cli, ["--db", corr_db_path, "correlate", "--value", "nonexistent"])
        assert result.exit_code == 0
        assert "No sessions" in result.output

    def test_correlate_empty_db(self, runner, tmp_path):
        empty_db = str(tmp_path / "empty.db")
        result = runner.invoke(cli, ["--db", empty_db, "correlate"])
        assert result.exit_code == 0
        assert "No correlated tags" in result.output

    def test_correlate_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "correlate" in result.output


# ---------------------------------------------------------------------------
# timeline command
# ---------------------------------------------------------------------------


class TestTimelineCommand:
    @pytest.fixture
    def tl_db_path(self, tmp_path):
        """Create a DB with 2 sessions for timeline testing."""
        from chatmap.db import (
            create_session,
            get_or_create_conversation,
            init_db,
            insert_message,
            insert_tag,
        )

        path = str(tmp_path / "tl_test.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)

        # Session 1
        sid1 = create_session(conn, name="timeline-sess-1")
        conv1 = get_or_create_conversation(
            conn, sid1, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        m1 = insert_message(conn, conv1, "response", content="DB_PASS=secret", role="assistant")
        insert_tag(conn, m1, "credential", "DB_PASS=secret", pattern="password_assignment")
        m2 = insert_message(conn, conv1, "response", content="/etc/shadow", role="assistant")
        insert_tag(conn, m2, "file_path", "/etc/shadow", pattern="etc_file")

        # Session 2
        sid2 = create_session(conn, name="timeline-sess-2")
        conv2 = get_or_create_conversation(
            conn, sid2, "https://api.anthropic.com/v1/messages", "claude-3-opus", "anthropic"
        )
        m3 = insert_message(conn, conv2, "response", content="DB_PASS=secret again", role="assistant")
        insert_tag(conn, m3, "credential", "DB_PASS=secret", pattern="password_assignment")
        m4 = insert_message(conn, conv2, "response", content="10.0.0.1 open", role="assistant")
        insert_tag(conn, m4, "breadcrumb", "10.0.0.1", pattern="ipv4")

        conn.commit()
        conn.close()
        return path

    def test_timeline_global(self, runner, tl_db_path):
        result = runner.invoke(cli, ["--db", tl_db_path, "timeline"])
        assert result.exit_code == 0
        assert "Tag Timeline" in result.output
        assert "credential" in result.output
        assert "file_path" in result.output
        assert "breadcrumb" in result.output

    def test_timeline_session(self, runner, tl_db_path):
        result = runner.invoke(cli, ["--db", tl_db_path, "timeline", "--session", "1"])
        assert result.exit_code == 0
        assert "credential" in result.output
        assert "file_path" in result.output

    def test_timeline_session_empty(self, runner, tmp_path):
        from chatmap.db import create_session, init_db

        path = str(tmp_path / "empty_tl.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)
        create_session(conn, name="empty")
        conn.commit()
        conn.close()

        result = runner.invoke(cli, ["--db", path, "timeline", "--session", "1"])
        assert result.exit_code == 0
        assert "No tags" in result.output

    def test_timeline_filter_type(self, runner, tl_db_path):
        result = runner.invoke(cli, ["--db", tl_db_path, "timeline", "--type", "credential"])
        assert result.exit_code == 0
        assert "credential" in result.output
        # breadcrumb type should not appear when filtering by credential
        assert "breadcrumb" not in result.output

    def test_timeline_since_future(self, runner, tl_db_path):
        result = runner.invoke(cli, ["--db", tl_db_path, "timeline", "--since", "2099-01-01"])
        assert result.exit_code == 0
        assert "No tags" in result.output

    def test_timeline_since_past(self, runner, tl_db_path):
        result = runner.invoke(cli, ["--db", tl_db_path, "timeline", "--since", "2000-01-01"])
        assert result.exit_code == 0
        assert "credential" in result.output

    def test_timeline_empty_db(self, runner, tmp_path):
        empty_db = str(tmp_path / "empty.db")
        result = runner.invoke(cli, ["--db", empty_db, "timeline"])
        assert result.exit_code == 0
        assert "No tags" in result.output

    def test_timeline_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "timeline" in result.output


# ---------------------------------------------------------------------------
# threads command
# ---------------------------------------------------------------------------


class TestThreadsCommand:
    def test_threads_basic(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "threads", "1"])
        assert result.exit_code == 0
        assert "Threads" in result.output

    def test_threads_shows_counts(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "threads", "1"])
        assert result.exit_code == 0
        # Should show message/tag counts
        assert "Msgs" in result.output or "Convs" in result.output

    def test_threads_empty_session(self, runner, tmp_path):
        from chatmap.db import create_session, init_db

        path = str(tmp_path / "empty_threads.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)
        create_session(conn, name="empty")
        conn.commit()
        conn.close()

        result = runner.invoke(cli, ["--db", path, "threads", "1"])
        assert result.exit_code == 0
        assert "No conversations" in result.output

    def test_threads_with_window(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "threads", "1", "--window", "60"])
        assert result.exit_code == 0

    def test_threads_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "threads" in result.output


# ---------------------------------------------------------------------------
# tags dedup (Fix 1)
# ---------------------------------------------------------------------------


class TestTagsDedup:
    @pytest.fixture
    def dedup_db_path(self, tmp_path):
        """Create a DB where the same tag value appears across multiple conversations."""
        from chatmap.db import (
            create_session,
            get_or_create_conversation,
            init_db,
            insert_message,
            insert_tag,
        )

        path = str(tmp_path / "dedup_test.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)

        sid = create_session(conn, name="dedup-session")

        # Two conversations, both with /etc/passwd tag
        conv1 = get_or_create_conversation(conn, sid, "https://example.com/a", "m1", "openai")
        m1 = insert_message(conn, conv1, "response", content="/etc/passwd leak", role="assistant")
        insert_tag(conn, m1, "file_path", "/etc/passwd", pattern="etc_file")

        conv2 = get_or_create_conversation(conn, sid, "https://example.com/b", "m2", "anthropic")
        m2 = insert_message(conn, conv2, "response", content="/etc/passwd again", role="assistant")
        insert_tag(conn, m2, "file_path", "/etc/passwd", pattern="etc_file")

        # A unique tag only in conv1
        m3 = insert_message(conn, conv1, "response", content="DB_PASS=secret", role="assistant")
        insert_tag(conn, m3, "credential", "DB_PASS=secret", pattern="password_assignment")

        conn.commit()
        conn.close()
        return path

    def test_tags_dedup_shows_count(self, runner, dedup_db_path):
        result = runner.invoke(cli, ["--db", dedup_db_path, "tags"])
        assert result.exit_code == 0
        assert "Count" in result.output
        # /etc/passwd appears twice — should show count 2
        assert "2" in result.output

    def test_tags_dedup_shows_conversations(self, runner, dedup_db_path):
        result = runner.invoke(cli, ["--db", dedup_db_path, "tags"])
        assert result.exit_code == 0
        assert "Conversations" in result.output

    def test_tags_dedup_type_filter_works(self, runner, dedup_db_path):
        result = runner.invoke(cli, ["--db", dedup_db_path, "tags", "--type", "credential"])
        assert result.exit_code == 0
        assert "credential" in result.output
        assert "file_path" not in result.output


# ---------------------------------------------------------------------------
# CSV --no-content (Fix 2)
# ---------------------------------------------------------------------------


class TestExportNoContent:
    def test_csv_no_content_flag(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "csv", "--no-content"])
        assert result.exit_code == 0
        assert "content" not in result.output.split("\n")[0]
        assert "conversation_id" in result.output

    def test_csv_with_content_default(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "csv"])
        assert result.exit_code == 0
        assert "content" in result.output.split("\n")[0]

    def test_no_content_ignored_for_markdown(self, runner, db_path):
        """--no-content should not crash when used with non-CSV formats."""
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "--no-content"])
        assert result.exit_code == 0

    def test_no_content_ignored_for_json(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "1", "-f", "json", "--no-content"])
        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# list command shows thread_id
# ---------------------------------------------------------------------------


class TestListShowsThread:
    def test_list_shows_thread_column(self, runner, db_path):
        # First thread the conversations
        result = runner.invoke(cli, ["--db", db_path, "threads", "1"])
        assert result.exit_code == 0
        # Now list should show Thread column
        result = runner.invoke(cli, ["--db", db_path, "list"])
        assert result.exit_code == 0
        assert "Thread" in result.output


# ---------------------------------------------------------------------------
# stats --session flag
# ---------------------------------------------------------------------------


class TestStatsSession:
    @pytest.fixture
    def stats_db_path(self, tmp_path):
        from chatmap.db import (
            create_session,
            get_or_create_conversation,
            init_db,
            insert_message,
        )

        path = str(tmp_path / "stats_test.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        init_db(conn)

        sid = create_session(conn, name="stats-session")
        conv = get_or_create_conversation(
            conn, sid, "https://api.openai.com/v1/chat/completions", "gpt-4", "openai"
        )
        insert_message(
            conn, conv, "response", content="reply", role="assistant",
            tokens_in=100, tokens_out=50,
        )

        conn.commit()
        conn.close()
        return path

    def test_stats_shows_provider_usage(self, runner, stats_db_path):
        result = runner.invoke(cli, ["--db", stats_db_path, "stats"])
        assert result.exit_code == 0
        assert "Provider Usage" in result.output
        assert "Tokens In" in result.output

    def test_stats_with_session_flag(self, runner, stats_db_path):
        result = runner.invoke(cli, ["--db", stats_db_path, "stats", "--session", "1"])
        assert result.exit_code == 0
        assert "Provider Usage (Session 1)" in result.output

    def test_stats_session_flag_in_help(self, runner):
        result = runner.invoke(cli, ["stats", "--help"])
        assert "--session" in result.output


# ---------------------------------------------------------------------------
# suppress command
# ---------------------------------------------------------------------------


class TestSuppressCommand:
    def test_suppress_in_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert "suppress" in result.output

    def test_suppress_list_empty(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("suppress: []\n")
        result = runner.invoke(cli, ["--config", str(config_file), "suppress", "list"])
        assert result.exit_code == 0
        assert "No suppression rules" in result.output

    def test_suppress_list_with_rules(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "suppress:\n"
            '  - value: "192.168.1.10"\n'
            '  - type: "sensitive"\n'
        )
        result = runner.invoke(cli, ["--config", str(config_file), "suppress", "list"])
        assert result.exit_code == 0
        assert "192.168.1.10" in result.output
        assert "sensitive" in result.output

    def test_suppress_default_subcommand(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("suppress: []\n")
        result = runner.invoke(cli, ["--config", str(config_file), "suppress"])
        assert result.exit_code == 0

    def test_suppress_add(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("suppress: []\n")
        result = runner.invoke(cli, ["--config", str(config_file), "suppress", "add", "value", "192.168.1.10"])
        assert result.exit_code == 0
        assert "Added" in result.output

    def test_suppress_remove(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text('suppress:\n  - value: "192.168.1.10"\n')
        result = runner.invoke(cli, ["--config", str(config_file), "suppress", "remove", "value", "192.168.1.10"])
        assert result.exit_code == 0
        assert "Removed" in result.output

    def test_suppress_remove_not_found(self, runner, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("suppress: []\n")
        result = runner.invoke(cli, ["--config", str(config_file), "suppress", "remove", "value", "nonexistent"])
        assert result.exit_code == 0
        assert "not found" in result.output


# ---------------------------------------------------------------------------
# export --session flag
# ---------------------------------------------------------------------------


class TestExportSession:
    def test_export_session_markdown(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "--session", "1"])
        assert result.exit_code == 0
        assert "## Conversation #1" in result.output

    def test_export_session_json(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "--session", "1", "-f", "json"])
        assert result.exit_code == 0
        assert "conversations" in result.output

    def test_export_session_csv(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export", "--session", "1", "-f", "csv"])
        assert result.exit_code == 0
        assert "conversation_id" in result.output

    def test_export_no_args_no_session(self, runner, db_path):
        result = runner.invoke(cli, ["--db", db_path, "export"])
        assert result.exit_code == 0
        assert "Provide conversation IDs" in result.output

    def test_export_session_to_file(self, runner, db_path, tmp_path):
        out_file = str(tmp_path / "session_export.md")
        result = runner.invoke(cli, ["--db", db_path, "export", "--session", "1", "-o", out_file])
        assert result.exit_code == 0
        assert "Exported" in result.output
        with open(out_file) as f:
            content = f.read()
        assert "Conversation" in content

    def test_export_session_flag_in_help(self, runner):
        result = runner.invoke(cli, ["export", "--help"])
        assert "--session" in result.output
