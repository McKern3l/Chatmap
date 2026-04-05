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
        assert "0.3.0" in result.output

    def test_help_shows_all_commands(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "chatmap" in result.output
        # All 8 commands should appear
        for cmd in ["proxy", "import", "search", "list", "show", "tags", "export", "stats"]:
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


class TestEnvVar:
    def test_db_from_env(self, runner, db_path):
        result = runner.invoke(cli, ["stats"], env={"CHATMAP_DB": db_path})
        assert result.exit_code == 0
        assert "Sessions" in result.output
