"""Click CLI for chatmap -- AI red team conversation mapper."""

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from chatmap import __version__
from chatmap.db import (
    get_conversation_messages,
    get_db,
    get_stats,
    get_tags,
    init_db,
    list_conversations,
    search_messages,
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
@click.pass_context
def cli(ctx: click.Context, db: str | None) -> None:
    """chatmap -- AI red team conversation mapper."""
    ctx.ensure_object(dict)
    ctx.obj["db_path"] = db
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
@click.option("--host", default="127.0.0.1", help="Host to bind the proxy.")
@click.option("--port", "-p", default=8888, type=int, help="Port to bind the proxy.")
@click.option("--session", "-s", default=None, help="Session name.")
@click.pass_context
def proxy(ctx: click.Context, host: str, port: int, session: str | None) -> None:
    """Start the LLM intercepting proxy."""
    from chatmap.proxy import start_proxy  # lazy import

    start_proxy(host, port, ctx.obj["db_path"], session)


# ---------------------------------------------------------------------------
# 2. import
# ---------------------------------------------------------------------------
@cli.command("import")
@click.argument("path", type=click.Path(exists=True))
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["jsonl", "json", "auto"]),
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
        result = import_file(conn, path, fmt=fmt, session_name=session)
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
        table.add_column("Started", width=20)

        for c in convs:
            table.add_row(
                str(c.get("id", "")),
                c.get("endpoint", ""),
                c.get("model", "") or "",
                c.get("provider", ""),
                str(c.get("message_count", 0)),
                str(c.get("tag_count", 0)),
                c.get("started_at", ""),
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
    """List all detected tags."""
    conn = _get_conn(ctx)
    try:
        tag_list = get_tags(conn, tag_type=tag_type, conversation_id=conversation)

        if not tag_list:
            console.print("[yellow]No tags found.[/yellow]")
            return

        table = Table(title="Tags", show_lines=True)
        table.add_column("Type", style="bold red", width=12)
        table.add_column("Value", style="yellow", ratio=2, overflow="fold")
        table.add_column("Pattern", style="dim", width=20)
        table.add_column("Conv", style="cyan", width=5)
        table.add_column("Provider", style="magenta", width=12)

        for t in tag_list:
            table.add_row(
                t.get("tag_type", ""),
                t.get("tag_value", ""),
                t.get("pattern", "") or "",
                str(t.get("conversation_id", "")),
                t.get("provider", ""),
            )

        console.print(table)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 7. export
# ---------------------------------------------------------------------------
@cli.command()
@click.argument("conversation_ids", nargs=-1, type=int, required=True)
@click.option("--output", "-o", default=None, type=click.Path(), help="Output file path.")
@click.option("--tag-type", "-t", default=None, help="Filter by tag type.")
@click.pass_context
def export(
    ctx: click.Context,
    conversation_ids: tuple[int, ...],
    output: str | None,
    tag_type: str | None,
) -> None:
    """Export evidence blocks for given conversations."""
    from chatmap.exporter import export_multiple  # lazy import

    conn = _get_conn(ctx)
    try:
        result = export_multiple(
            conn, list(conversation_ids), tag_filter=tag_type
        )

        if output:
            with open(output, "w") as f:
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
@click.pass_context
def stats(ctx: click.Context) -> None:
    """Show summary statistics for the database."""
    conn = _get_conn(ctx)
    try:
        s = get_stats(conn)

        console.print(Panel(BANNER, style="bold"))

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
    finally:
        conn.close()
