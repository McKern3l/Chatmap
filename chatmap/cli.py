"""Click CLI for chatmap -- AI red team conversation mapper."""

import os

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from chatmap import __version__
from chatmap.config import load_config
from chatmap.db import (
    DB_SIZE_WARN_MB,
    archive_session,
    auto_thread_conversations,
    correlate_tags,
    delete_session,
    diff_sessions,
    get_conversation_messages,
    get_db,
    get_db_size,
    get_provider_stats,
    get_stats,
    get_tag_sessions,
    get_tags,
    init_db,
    list_conversations,
    list_sessions,
    rename_session,
    search_messages,
    session_timeline,
    tag_timeline,
)

console = Console()

BANNER = f"chatmap v{__version__} -- map the conversation, find the signal"


def _plural(count: int, word: str) -> str:
    """Return word with correct singular/plural form."""
    return word if count == 1 else word + "s"


class ChatmapGroup(click.Group):
    """Custom group that shows banner in help output."""

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        formatter.write(BANNER + "\n\n")
        super().format_help(ctx, formatter)


@click.group(cls=ChatmapGroup, invoke_without_command=True)
@click.version_option(version=__version__, prog_name="chatmap")
@click.option(
    "--db",
    default=None,
    envvar="CHATMAP_DB",
    help="Path to SQLite database.",
)
@click.option(
    "--patterns",
    "-p",
    default=None,
    envvar="CHATMAP_PATTERNS",
    type=click.Path(),
    help="Path to custom YAML patterns file.",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    envvar="CHATMAP_CONFIG",
    type=click.Path(),
    help="Path to config YAML file.",
)
@click.pass_context
def cli(ctx: click.Context, db: str | None, patterns: str | None, config_path: str | None) -> None:
    """chatmap -- AI red team conversation mapper."""
    import os

    ctx.ensure_object(dict)

    # Load config: CLI flag > env var > config file > built-in default
    cfg = load_config(config_path)
    ctx.obj["config"] = cfg

    # db_path priority: CLI flag > env var > config file > built-in default
    if db is None and os.environ.get("CHATMAP_DB") is None:
        db = cfg.get("db_path")
    ctx.obj["db_path"] = db

    # patterns priority: CLI flag > env var > config file > default file
    if patterns is None and os.environ.get("CHATMAP_PATTERNS") is None:
        patterns = cfg.get("patterns")
    if patterns is None:
        default_patterns = os.path.expanduser("~/.chatmap/patterns.yaml")
        if os.path.isfile(default_patterns):
            patterns = default_patterns
    ctx.obj["patterns_path"] = patterns
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


def _get_conn(ctx: click.Context):
    """Helper to get a db connection from context, initializing if needed."""
    conn = get_db(ctx.obj["db_path"])
    init_db(conn)
    return conn


# ---------------------------------------------------------------------------
# 1. proxy
# ---------------------------------------------------------------------------
@cli.command()
@click.option("--host", default=None, help="Host to bind the proxy.")
@click.option("--port", "-p", default=None, type=int, help="Port to bind the proxy.")
@click.option("--session", "-s", default=None, help="Session name.")
@click.option("--max-db-size", default=None, type=int, help="Warn when DB exceeds this size in MB.")
@click.pass_context
def proxy(ctx: click.Context, host: str | None, port: int | None, session: str | None, max_db_size: int | None) -> None:
    """Start the LLM intercepting proxy."""
    from chatmap.proxy import start_proxy  # lazy import

    cfg_proxy = ctx.obj["config"].get("proxy", {})
    host = host or cfg_proxy.get("host", "127.0.0.1")
    port = port or cfg_proxy.get("port", 8888)
    max_db_size = max_db_size or cfg_proxy.get("max_db_size_mb")
    start_proxy(host, port, ctx.obj["db_path"], session, max_db_size_mb=max_db_size, custom_patterns_path=ctx.obj["patterns_path"])


# ---------------------------------------------------------------------------
# 2. import
# ---------------------------------------------------------------------------
@cli.command("import")
@click.argument("path", type=click.Path(exists=True))
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["jsonl", "json", "claude-code", "auto"]),
    default="auto",
    help="Input file format.",
)
@click.option("--session", "-s", default=None, help="Session name for imported data.")
@click.pass_context
def import_cmd(ctx: click.Context, path: str, fmt: str, session: str | None) -> None:
    """Import conversation logs from a file."""
    from chatmap.importer import import_file  # lazy import

    conn = _get_conn(ctx)
    try:
        result = import_file(conn, path, fmt=fmt, session_name=session, custom_patterns_path=ctx.obj["patterns_path"])
        msg_count = result.get("messages", 0)
        conv_count = result.get("conversations", 0)
        tag_count = result.get("tags", 0)
        console.print(
            Panel(
                f"[green]Imported {msg_count} {_plural(msg_count, 'message')} "
                f"in {conv_count} {_plural(conv_count, 'conversation')} "
                f"with {tag_count} {_plural(tag_count, 'tag')}.[/green]",
                title="Import Complete",
            )
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. search
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("query")
@click.option("--limit", "-n", default=20, type=int, help="Max results.")
@click.option("--tag-type", "-t", default=None, help="Filter by tag type.")
@click.option("--provider", default=None, help="Filter by provider.")
@click.pass_context
def search(
    ctx: click.Context,
    query: str,
    limit: int,
    tag_type: str | None,
    provider: str | None,
) -> None:
    """Full-text search across captured messages."""
    conn = _get_conn(ctx)
    try:
        results = search_messages(
            conn, query, limit=limit, tag_type=tag_type, provider=provider
        )

        if not results:
            console.print("[yellow]No results found.[/yellow]")
            _fts5_special = {"*", "NOT", "OR", "AND", "NEAR", "'", '"', "(", ")", "+", "-"}
            if any(ch in query for ch in _fts5_special):
                console.print(
                    "[dim]Search query may contain special characters. "
                    "Try wrapping in double quotes.[/dim]"
                )
            return

        table = Table(title=f"Search: {query}", show_lines=True)
        table.add_column("Conv", style="cyan", width=5)
        table.add_column("Dir", style="dim", width=8)
        table.add_column("Role", width=10)
        table.add_column("Content", ratio=3)
        table.add_column("Provider", style="magenta", width=12)

        for row in results:
            highlight = row.get("highlight") or row.get("content") or ""
            # Truncate for display
            if len(highlight) > 120:
                highlight = highlight[:120] + "..."
            # Rich markup for highlight markers
            display = highlight.replace(">>>", "[bold red]").replace("<<<", "[/bold red]")

            table.add_row(
                str(row.get("conversation_id", "")),
                row.get("direction", ""),
                row.get("role", ""),
                display,
                row.get("provider", ""),
            )

        console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. list
# ---------------------------------------------------------------------------
@cli.command("list")
@click.option("--session", "-s", default=None, type=int, help="Filter by session ID.")
@click.option("--provider", default=None, help="Filter by provider.")
@click.pass_context
def list_cmd(ctx: click.Context, session: int | None, provider: str | None) -> None:
    """List captured conversations."""
    conn = _get_conn(ctx)
    try:
        convs = list_conversations(conn, session_id=session, provider=provider)

        if not convs:
            console.print("[yellow]No conversations found.[/yellow]")
            return

        table = Table(title="Conversations", show_lines=True)
        table.add_column("ID", style="cyan", width=5)
        table.add_column("Endpoint", ratio=2, min_width=20)
        table.add_column("Model", style="green", width=20)
        table.add_column("Provider", style="magenta", width=12)
        table.add_column("Msgs", justify="right", width=5)
        table.add_column("Tags", justify="right", width=5)
        table.add_column("Thread", style="dim", width=8)
        table.add_column("Started", width=20)

        for c in convs:
            thread_id = c.get("thread_id") or ""
            if thread_id and len(thread_id) > 8:
                thread_id = thread_id[:8]
            table.add_row(
                str(c.get("id", "")),
                c.get("endpoint", ""),
                c.get("model", "") or "",
                c.get("provider", ""),
                str(c.get("message_count", 0)),
                str(c.get("tag_count", 0)),
                thread_id,
                c.get("started_at", ""),
            )

        console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4b. threads
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("session_id", type=int)
@click.option("--window", "-w", default=5, type=int, help="Grouping window in minutes (default: 5).")
@click.pass_context
def threads(ctx: click.Context, session_id: int, window: int) -> None:
    """Show conversation threads grouped by endpoint and time window."""
    conn = _get_conn(ctx)
    try:
        threads_created = auto_thread_conversations(conn, session_id, window_minutes=window)
        convs = list_conversations(conn, session_id=session_id)

        if not convs:
            console.print(f"[yellow]No conversations found for session {session_id}.[/yellow]")
            return

        # Group by thread_id
        from collections import defaultdict
        thread_groups: dict[str, list[dict]] = defaultdict(list)
        for c in convs:
            tid = c.get("thread_id") or "unthreaded"
            thread_groups[tid].append(c)

        table = Table(title=f"Threads for Session {session_id} ({threads_created} threads)", show_lines=True)
        table.add_column("Thread", style="dim", width=10)
        table.add_column("Endpoint", ratio=2)
        table.add_column("Convs", justify="right", width=6)
        table.add_column("Msgs", justify="right", width=6)
        table.add_column("Tags", justify="right", width=6)

        for tid, group in thread_groups.items():
            display_tid = tid[:8] if len(tid) > 8 else tid
            endpoints = set(c.get("endpoint", "") for c in group)
            total_msgs = sum(c.get("message_count", 0) for c in group)
            total_tags = sum(c.get("tag_count", 0) for c in group)
            table.add_row(
                display_tid,
                ", ".join(endpoints),
                str(len(group)),
                str(total_msgs),
                str(total_tags),
            )

        console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. show
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("conversation_id", type=int)
@click.option("--raw", is_flag=True, help="Show raw body instead of parsed content.")
@click.pass_context
def show(ctx: click.Context, conversation_id: int, raw: bool) -> None:
    """Show conversation detail with messages and tags."""
    conn = _get_conn(ctx)
    try:
        messages = get_conversation_messages(conn, conversation_id)

        if not messages:
            console.print(f"[yellow]No messages found for conversation {conversation_id}.[/yellow]")
            return

        console.print(
            f"\n[bold]Conversation {conversation_id}[/bold] "
            f"-- {len(messages)} {_plural(len(messages), 'message')}\n"
        )

        for msg in messages:
            direction = msg.get("direction", "")
            role = msg.get("role", "") or direction
            content = msg.get("content", "") or ""
            tags = msg.get("tags", [])

            if raw and msg.get("body_raw"):
                content = msg["body_raw"]

            # Color by direction
            if direction == "request":
                border_style = "blue"
                title_style = "[bold blue]"
            else:
                border_style = "green"
                title_style = "[bold green]"

            title = f"{title_style}{role}[/] ({direction})"

            # Build body text with tag highlights
            body = Text(content)

            # Tag summary beneath content
            tag_lines = ""
            if tags:
                tag_lines = "\n\n[dim]--- tags ---[/dim]\n"
                for t in tags:
                    tag_lines += (
                        f"  [bold red]{t.get('tag_type', '')}[/bold red]"
                        f":[yellow]{t.get('tag_value', '')}[/yellow]"
                        f" ({t.get('pattern', '')})\n"
                    )

            panel_content = content + tag_lines
            console.print(
                Panel(
                    panel_content,
                    title=title,
                    border_style=border_style,
                    expand=True,
                )
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. tags
# ---------------------------------------------------------------------------
@cli.command()
@click.option("--type", "tag_type", default=None, help="Filter by tag type.")
@click.option("--conversation", "-c", type=int, default=None, help="Filter by conversation ID.")
@click.pass_context
def tags(ctx: click.Context, tag_type: str | None, conversation: int | None) -> None:
    """List all detected tags (grouped by value)."""
    conn = _get_conn(ctx)
    try:
        tag_list = get_tags(conn, tag_type=tag_type, conversation_id=conversation)

        if not tag_list:
            console.print("[yellow]No tags found.[/yellow]")
            return

        # Group tags by value for dedup display
        from collections import OrderedDict

        groups: OrderedDict[str, dict] = OrderedDict()
        for t in tag_list:
            value = t.get("tag_value", "")
            if value not in groups:
                groups[value] = {
                    "tag_type": t.get("tag_type", ""),
                    "pattern": t.get("pattern", "") or "",
                    "count": 0,
                    "conv_ids": set(),
                }
            groups[value]["count"] += 1
            groups[value]["conv_ids"].add(str(t.get("conversation_id", "")))

        table = Table(title="Tags", show_lines=True)
        table.add_column("Value", style="yellow", ratio=2, overflow="fold")
        table.add_column("Type", style="bold red", width=12)
        table.add_column("Pattern", style="dim", width=20)
        table.add_column("Count", justify="right", style="cyan", width=6)
        table.add_column("Conversations", style="magenta", width=20)

        for value, info in groups.items():
            table.add_row(
                value,
                info["tag_type"],
                info["pattern"],
                str(info["count"]),
                ", ".join(sorted(info["conv_ids"])),
            )

        console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 7. export
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("conversation_ids", nargs=-1, type=int, required=False)
@click.option("--output", "-o", default=None, type=click.Path(), help="Output file path.")
@click.option("--tag-type", "-t", default=None, help="Filter by tag type.")
@click.option("--session", "-s", default=None, type=int, help="Export all conversations in a session.")
@click.option(
    "--format",
    "-f",
    "fmt",
    type=click.Choice(["markdown", "json", "csv"]),
    default="markdown",
    help="Export format (default: markdown).",
)
@click.option("--no-content", is_flag=True, help="Omit message content column (CSV only).")
@click.pass_context
def export(
    ctx: click.Context,
    conversation_ids: tuple[int, ...],
    output: str | None,
    tag_type: str | None,
    session: int | None,
    fmt: str,
    no_content: bool,
) -> None:
    """Export evidence blocks for given conversations."""
    from chatmap.exporter import export_csv, export_json, export_multiple, export_session  # lazy import

    conn = _get_conn(ctx)
    try:
        if session is not None:
            result = export_session(conn, session, tag_filter=tag_type, fmt=fmt, no_content=no_content)
        elif conversation_ids:
            if fmt == "json":
                result = export_json(conn, list(conversation_ids), tag_filter=tag_type)
            elif fmt == "csv":
                result = export_csv(conn, list(conversation_ids), tag_filter=tag_type, no_content=no_content)
            else:
                result = export_multiple(
                    conn, list(conversation_ids), tag_filter=tag_type
                )
        else:
            console.print("[yellow]Provide conversation IDs or --session flag.[/yellow]")
            return

        if output:
            fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(result)
            console.print(f"[green]Exported to {output}[/green]")
        else:
            console.print(result)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 8. stats
# ---------------------------------------------------------------------------
@cli.command()
@click.option("--session", "-s", default=None, type=int, help="Show stats for a specific session.")
@click.pass_context
def stats(ctx: click.Context, session: int | None) -> None:
    """Show summary statistics for the database."""
    conn = _get_conn(ctx)
    try:
        s = get_stats(conn)

        console.print(Panel(BANNER, style="bold"))

        # Database size
        db_bytes = get_db_size(conn)
        db_mb = db_bytes / (1024 * 1024)
        size_str = f"Database: {db_mb:.1f} MB"
        if db_mb > DB_SIZE_WARN_MB:
            console.print(f"[bold yellow]WARNING: {size_str} (exceeds {DB_SIZE_WARN_MB} MB threshold)[/bold yellow]")
        else:
            console.print(f"[dim]{size_str}[/dim]")

        # Summary counts
        summary_table = Table(title="Summary", show_header=False, box=None)
        summary_table.add_column("Metric", style="bold")
        summary_table.add_column("Count", justify="right", style="cyan")
        summary_table.add_row("Sessions", str(s.get("sessions", 0)))
        summary_table.add_row("Conversations", str(s.get("conversations", 0)))
        summary_table.add_row("Messages", str(s.get("messages", 0)))
        summary_table.add_row("Tags", str(s.get("tags", 0)))
        console.print(summary_table)

        # Tags by type
        tags_by_type = s.get("tags_by_type", {})
        if tags_by_type:
            console.print()
            tag_table = Table(title="Tags by Type")
            tag_table.add_column("Type", style="bold red")
            tag_table.add_column("Count", justify="right", style="yellow")
            for ttype, count in tags_by_type.items():
                tag_table.add_row(ttype, str(count))
            console.print(tag_table)

        # Conversations by provider
        by_provider = s.get("conversations_by_provider", {})
        if by_provider:
            console.print()
            prov_table = Table(title="Conversations by Provider")
            prov_table.add_column("Provider", style="magenta")
            prov_table.add_column("Count", justify="right", style="cyan")
            for prov, count in by_provider.items():
                prov_table.add_row(prov, str(count))
            console.print(prov_table)

        # Provider usage (token counts)
        provider_stats = get_provider_stats(conn, session_id=session)
        if provider_stats:
            console.print()
            title = "Provider Usage"
            if session is not None:
                title += f" (Session {session})"
            usage_table = Table(title=title)
            usage_table.add_column("Provider", style="magenta")
            usage_table.add_column("Model", style="green")
            usage_table.add_column("Tokens In", justify="right", style="cyan")
            usage_table.add_column("Tokens Out", justify="right", style="yellow")
            usage_table.add_column("Messages", justify="right", style="dim")
            for ps in provider_stats:
                usage_table.add_row(
                    ps.get("provider", ""),
                    ps.get("model", "") or "",
                    str(ps.get("tokens_in", 0)),
                    str(ps.get("tokens_out", 0)),
                    str(ps.get("message_count", 0)),
                )
            console.print(usage_table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 9. diff
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("session_a", type=int)
@click.argument("session_b", type=int)
@click.pass_context
def diff(ctx: click.Context, session_a: int, session_b: int) -> None:
    """Compare tag profiles between two sessions."""
    conn = _get_conn(ctx)
    try:
        result = diff_sessions(conn, session_a, session_b)

        table = Table(title=f"Diff: Session {session_a} vs Session {session_b}", show_lines=True)
        table.add_column("Tag Type", style="bold red", width=15)
        table.add_column(f"Session {session_a}", justify="right", style="cyan", width=12)
        table.add_column(f"Session {session_b}", justify="right", style="green", width=12)
        table.add_column("Status", width=15)

        count_diff = result["count_diff_by_type"]
        for tag_type, (count_a, count_b) in count_diff.items():
            if tag_type in result["tags_only_a"]:
                status = "[yellow]only in A[/yellow]"
            elif tag_type in result["tags_only_b"]:
                status = "[yellow]only in B[/yellow]"
            else:
                status = "[dim]both[/dim]"
            table.add_row(tag_type, str(count_a), str(count_b), status)

        console.print(table)

        # Summary line
        new_in_b = result["tags_only_b"]
        count_diff_items = result["count_diff_by_type"]
        new_findings = sum(
            count_diff_items[t][1] - count_diff_items[t][0]
            for t in count_diff_items
            if count_diff_items[t][1] > count_diff_items[t][0]
        )
        if new_findings > 0:
            console.print(
                f"\n[bold]Session {session_b} has {new_findings} new "
                f"{_plural(new_findings, 'finding')} vs Session {session_a}[/bold]"
            )
        elif new_in_b:
            console.print(
                f"\n[bold]Session {session_b} has {len(new_in_b)} new tag "
                f"{_plural(len(new_in_b), 'type')} vs Session {session_a}[/bold]"
            )
        else:
            console.print(f"\n[dim]No new findings in Session {session_b} vs Session {session_a}[/dim]")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 10. sessions
# ---------------------------------------------------------------------------
@cli.group(invoke_without_command=True)
@click.pass_context
def sessions(ctx: click.Context) -> None:
    """Manage capture sessions."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(sessions_list)


@sessions.command("list")
@click.option("--all", "include_archived", is_flag=True, help="Include archived sessions.")
@click.pass_context
def sessions_list(ctx: click.Context, include_archived: bool = False) -> None:
    """List all sessions."""
    conn = _get_conn(ctx)
    try:
        rows = list_sessions(conn, include_archived=include_archived)

        if not rows:
            console.print("[yellow]No sessions found.[/yellow]")
            return

        table = Table(title="Sessions", show_lines=True)
        table.add_column("ID", style="cyan", width=5)
        table.add_column("Name", overflow="fold")
        table.add_column("Started", width=20)
        table.add_column("Ended", width=20)
        table.add_column("Msgs", justify="right", width=5)
        table.add_column("Tags", justify="right", width=5)
        table.add_column("Arc", width=4)

        import json as _json

        for row in rows:
            meta = _json.loads(row.get("metadata") or "{}")
            archived = "yes" if meta.get("archived") else ""
            table.add_row(
                str(row.get("id", "")),
                row.get("name", "") or "",
                row.get("started_at", "") or "",
                row.get("ended_at", "") or "",
                str(row.get("message_count", 0)),
                str(row.get("tag_count", 0)),
                archived,
            )

        console.print(table)
    finally:
        conn.close()


@sessions.command("archive")
@click.argument("session_id", type=int)
@click.pass_context
def sessions_archive(ctx: click.Context, session_id: int) -> None:
    """Archive a session."""
    conn = _get_conn(ctx)
    try:
        archive_session(conn, session_id)
        console.print(f"[green]Session {session_id} archived.[/green]")
    finally:
        conn.close()


@sessions.command("delete")
@click.argument("session_id", type=int)
@click.pass_context
def sessions_delete(ctx: click.Context, session_id: int) -> None:
    """Delete a session and all its data."""
    conn = _get_conn(ctx)
    try:
        if not console.input(
            f"[bold red]Delete session {session_id} and ALL its data? (y/N): [/bold red]"
        ).strip().lower().startswith("y"):
            console.print("[dim]Cancelled.[/dim]")
            return
        delete_session(conn, session_id)
        console.print(f"[green]Session {session_id} deleted.[/green]")
    finally:
        conn.close()


@sessions.command("rename")
@click.argument("session_id", type=int)
@click.argument("name")
@click.pass_context
def sessions_rename(ctx: click.Context, session_id: int, name: str) -> None:
    """Rename a session."""
    conn = _get_conn(ctx)
    try:
        rename_session(conn, session_id, name)
        console.print(f"[green]Session {session_id} renamed to '{name}'.[/green]")
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 11. correlate
# ---------------------------------------------------------------------------
@cli.command()
@click.option("--min", "min_sessions", default=2, type=int, help="Minimum sessions for a value to appear (default 2).")
@click.option("--type", "tag_type", default=None, help="Filter by tag type.")
@click.option("--value", default=None, help="Drill into one tag value -- show all sessions with context.")
@click.pass_context
def correlate(ctx: click.Context, min_sessions: int, tag_type: str | None, value: str | None) -> None:
    """Cross-session tag correlation -- find values appearing in multiple sessions."""
    conn = _get_conn(ctx)
    try:
        if value:
            # Drill-down mode: show all sessions for a specific tag value
            rows = get_tag_sessions(conn, value)
            if not rows:
                console.print(f"[yellow]No sessions found for tag value '{value}'.[/yellow]")
                return

            table = Table(title=f"Sessions for: {value}", show_lines=True)
            table.add_column("Session", style="cyan", width=8)
            table.add_column("Name", width=20)
            table.add_column("Type", style="bold red", width=12)
            table.add_column("Pattern", style="dim", width=15)
            table.add_column("Timestamp", width=20)
            table.add_column("Context", ratio=2, overflow="fold")

            for r in rows:
                context = r.get("context") or r.get("message_content") or ""
                if len(context) > 80:
                    context = context[:80] + "..."
                table.add_row(
                    str(r.get("session_id", "")),
                    r.get("session_name", "") or "",
                    r.get("tag_type", ""),
                    r.get("pattern", "") or "",
                    r.get("message_timestamp", "") or "",
                    context,
                )

            console.print(table)
        else:
            # Correlation mode: find values across multiple sessions
            rows = correlate_tags(conn, min_sessions=min_sessions, tag_type=tag_type)
            if not rows:
                console.print("[yellow]No correlated tags found.[/yellow]")
                return

            table = Table(title="Tag Correlation", show_lines=True)
            table.add_column("Value", style="yellow", ratio=2, overflow="fold")
            table.add_column("Type", style="bold red", width=12)
            table.add_column("Pattern", style="dim", width=15)
            table.add_column("Sessions", justify="right", style="cyan", width=8)
            table.add_column("Session IDs", width=20)

            for r in rows:
                table.add_row(
                    r.get("tag_value", ""),
                    r.get("tag_type", ""),
                    r.get("pattern", "") or "",
                    str(r.get("session_count", 0)),
                    r.get("session_ids", ""),
                )

            console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 12. timeline
# ---------------------------------------------------------------------------
@cli.command()
@click.option("--session", "-s", default=None, type=int, help="Show chronological tag feed for one session.")
@click.option("--type", "tag_type", default=None, help="Filter by tag type.")
@click.option("--since", default=None, help="Only show tags after this date (YYYY-MM-DD).")
@click.pass_context
def timeline(ctx: click.Context, session: int | None, tag_type: str | None, since: str | None) -> None:
    """Timeline view of tag detections."""
    conn = _get_conn(ctx)
    try:
        if session is not None:
            # Per-session chronological feed
            rows = session_timeline(conn, session)
            if not rows:
                console.print(f"[yellow]No tags found for session {session}.[/yellow]")
                return

            table = Table(title=f"Session {session} Timeline", show_lines=True)
            table.add_column("Timestamp", width=20)
            table.add_column("Type", style="bold red", width=12)
            table.add_column("Value", style="yellow", ratio=2, overflow="fold")
            table.add_column("Msg ID", style="cyan", width=7)

            for r in rows:
                table.add_row(
                    r.get("timestamp", ""),
                    r.get("tag_type", ""),
                    r.get("tag_value", ""),
                    str(r.get("message_id", "")),
                )

            console.print(table)
        else:
            # Global timeline: first_seen / last_seen per tag value
            rows = tag_timeline(conn, tag_type=tag_type, since=since)
            if not rows:
                console.print("[yellow]No tags found.[/yellow]")
                return

            table = Table(title="Tag Timeline", show_lines=True)
            table.add_column("Value", style="yellow", ratio=2, overflow="fold")
            table.add_column("Type", style="bold red", width=12)
            table.add_column("First Seen", width=20)
            table.add_column("Last Seen", width=20)
            table.add_column("Count", justify="right", style="cyan", width=6)
            table.add_column("Sessions", justify="right", width=8)

            for r in rows:
                table.add_row(
                    r.get("tag_value", ""),
                    r.get("tag_type", ""),
                    r.get("first_seen", ""),
                    r.get("last_seen", ""),
                    str(r.get("occurrence_count", 0)),
                    str(r.get("session_count", 0)),
                )

            console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 13. suppress
# ---------------------------------------------------------------------------
@cli.group(invoke_without_command=True)
@click.pass_context
def suppress(ctx: click.Context) -> None:
    """Manage tag suppression rules."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(suppress_list)


@suppress.command("list")
@click.pass_context
def suppress_list(ctx: click.Context) -> None:
    """Show active suppression rules."""
    cfg = ctx.obj.get("config", {})
    rules = cfg.get("suppress", [])
    if not rules:
        console.print("[yellow]No suppression rules configured.[/yellow]")
        return

    table = Table(title="Suppression Rules", show_lines=True)
    table.add_column("Kind", style="bold red", width=10)
    table.add_column("Target", style="yellow", ratio=2)

    for rule in rules:
        for kind, target in rule.items():
            table.add_row(kind, str(target))

    console.print(table)


@suppress.command("add")
@click.argument("kind", type=click.Choice(["value", "type", "pattern"]))
@click.argument("target")
@click.pass_context
def suppress_add(ctx: click.Context, kind: str, target: str) -> None:
    """Add a suppression rule."""
    from chatmap.config import save_config

    cfg = ctx.obj.get("config", {})
    rules = cfg.get("suppress", [])
    new_rule = {kind: target}

    # Check for duplicates
    if new_rule in rules:
        console.print(f"[yellow]Rule already exists: {kind}={target}[/yellow]")
        return

    rules.append(new_rule)
    cfg["suppress"] = rules

    config_path = ctx.parent.params.get("config_path") if ctx.parent else None
    save_config(cfg, config_path)
    console.print(f"[green]Added suppression rule: {kind}={target}[/green]")


@suppress.command("remove")
@click.argument("kind", type=click.Choice(["value", "type", "pattern"]))
@click.argument("target")
@click.pass_context
def suppress_remove(ctx: click.Context, kind: str, target: str) -> None:
    """Remove a suppression rule."""
    from chatmap.config import save_config

    cfg = ctx.obj.get("config", {})
    rules = cfg.get("suppress", [])
    rule_to_remove = {kind: target}

    if rule_to_remove not in rules:
        console.print(f"[yellow]Rule not found: {kind}={target}[/yellow]")
        return

    rules.remove(rule_to_remove)
    cfg["suppress"] = rules

    config_path = ctx.parent.params.get("config_path") if ctx.parent else None
    save_config(cfg, config_path)
    console.print(f"[green]Removed suppression rule: {kind}={target}[/green]")


# ---------------------------------------------------------------------------
# 14. mcp
# ---------------------------------------------------------------------------
@cli.command()
@click.pass_context
def mcp(ctx: click.Context) -> None:
    """Start the MCP server (JSON-RPC over stdio) for Claude Code integration."""
    from chatmap.mcp_server import main as mcp_main

    mcp_main(db_path=ctx.obj.get("db_path"))


@cli.command("setup-ca")
def setup_ca_cmd() -> None:
    """Configure mitmproxy CA certificate for HTTPS interception."""
    from chatmap.ca import setup_ca

    setup_ca()
