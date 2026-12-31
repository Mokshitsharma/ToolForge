"""ToolForge command line: `build`, `audit` and `serve`."""

from __future__ import annotations

import os
from typing import Any

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from .designer import make_designer
from .graph import build_graph
from .runner import run_forge
from .spec_loader import has_address
from .tester import make_tester

app = typer.Typer(add_completion=False, help="Turn an OpenAPI spec into a working MCP server.")
console = Console()

_STEP_LABELS = {
    "read_spec": "Read spec",
    "address": "API address",
    "design": "Designed tool plan",
    "check_plan": "Checked plan",
    "give_up": "Gave up",
    "review": "Review",
    "generate": "Generated server",
    "validate": "Validated server",
    "test": "Live-tested tools",
    "audit": "Security audit",
}


@app.callback()
def main() -> None:
    """ToolForge: agents that build MCP servers."""
    load_dotenv()  # API keys from ./.env, if present


def pick_designer(choice: str) -> str:
    """`auto` uses whichever provider has a key, preferring the free ones."""
    if choice != "auto":
        return choice
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    return "heuristic"


def pick_tester(choice: str) -> str:
    if choice != "auto":
        return choice
    return "groq" if os.environ.get("GROQ_API_KEY") else "heuristic"


def _show_plan(plan: dict[str, Any]) -> None:
    table = Table(title=f"Tool plan: {plan['server_name']}", show_lines=True)
    table.add_column("Tool", style="bold cyan")
    table.add_column("Endpoint")
    table.add_column("Params")
    table.add_column("Description")
    for t in plan["tools"]:
        table.add_row(t["name"], t["op_key"], ", ".join(t["params"]) or "-", t["description"])
    console.print(table)


def _ask_review(plan: dict[str, Any]) -> dict[str, str]:
    _show_plan(plan)
    choice = typer.prompt("Approve this plan? [a]pprove / [r]evise / [x] reject", default="a")
    if choice.lower().startswith("r"):
        return {"action": "revise", "feedback": typer.prompt("What should change?")}
    if choice.lower().startswith("x"):
        return {"action": "reject"}
    return {"action": "approve"}


def _ask_address(question: dict[str, Any]) -> str:
    if question["error"]:
        console.print(f"[red]{question['error']}[/]")
    has = f"only the path {question['path']}" if question["path"] else "none"
    console.print(f"[yellow]The spec of {question['api_title']!r} gives no API address ({has}).[/]")
    return str(typer.prompt("API address, such as https://api.example.com/v1 (empty = decide later)", default="", show_default=False))


def _print_event(event: dict[str, Any]) -> None:
    if event["type"] == "step":
        label = _STEP_LABELS.get(event["node"], event["node"])
        console.print(f"[green]ok[/] {label} ({event['seconds']}s): {event['summary']}")


@app.command()
def build(
    spec: str = typer.Argument(..., help="Path or URL of an OpenAPI 3.x or Swagger 2.0 spec (JSON or YAML)"),
    out: str = typer.Option("", "--out", "-o", help="Output directory (default: generated/<name>)"),
    base_url: str = typer.Option("", help="The API's address. Asked for if the spec gives none; replaces the one in the spec"),
    designer: str = typer.Option("auto", help="auto | groq | gemini | claude | heuristic"),
    tester: str = typer.Option("auto", help="auto | groq | local | heuristic | none"),
    model: str = typer.Option("", help="Override the designer's model ID"),
    max_tools: int = typer.Option(12, help="Maximum number of tools in the server"),
    allow_writes: bool = typer.Option(
        False, "--allow-writes", help="Let the tester call tools that change data (use a sandbox API!)"
    ),
    max_test_rounds: int = typer.Option(2, help="Live-test/redesign rounds before stopping"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Approve tool plans without asking"),
) -> None:
    """Design, generate, live-test and audit an MCP server for SPEC."""
    d, t = pick_designer(designer), pick_tester(tester)
    console.print(f"designer: [bold]{d}[/] · tester: [bold]{t}[/]")
    graph = build_graph(make_designer(d, model or None), make_tester(t))
    try:
        state = run_forge(
            graph,
            {
                "source": spec,
                "out_dir": out,
                "base_url": base_url,
                "max_tools": max_tools,
                "auto_approve": yes,
                "allow_writes": allow_writes,
                "max_test_rounds": max_test_rounds,
            },
            review=_ask_review,
            emit=_print_event,
            ask_address=_ask_address,
        )
    except Exception as exc:  # API errors, rate limits, unreachable spec URLs...
        console.print(f"\n[bold red]Build stopped:[/] {exc.__class__.__name__}: {str(exc)[:500]}")
        raise typer.Exit(code=1) from None

    status = state.get("status")
    if status == "built":
        out_dir = os.path.dirname(state["files"][0])
        console.print(f"\n[bold green]Done.[/] MCP server and SCORECARD.md written to {out_dir}")
        if not has_address(state["api"]["base_url"]):
            var = f"{state['plan']['server_name'].upper()}_BASE_URL"
            console.print(f"[yellow]No API address: the spec gives none, so every call will fail until {var} is set.[/]")
            console.print("[yellow]You can also build again with --base-url.[/]")
        issues = (state.get("test_report") or {}).get("design_issues") or []
        if issues:
            console.print("[yellow]Open design issues after the last test round:[/]")
            for i in issues:
                console.print(f"  - {i}")
    elif status == "rejected":
        console.print("\n[yellow]Plan rejected. Nothing was written.[/]")
    else:
        console.print("\n[bold red]Build failed:[/]")
        for e in (state.get("report") or {}).get("errors") or state.get("feedback") or []:
            console.print(f"  - {e}")
        raise typer.Exit(code=1)


@app.command()
def audit(
    target: str = typer.Argument(..., help="server.py path, or a quoted stdio command line"),
    fail_under: int = typer.Option(0, help="Exit with an error if the score is below this"),
) -> None:
    """Security-audit any stdio MCP server."""
    from .auditor import audit_server

    report = audit_server(target)
    table = Table(title=f"Security score: {report.score}/100 ({report.tools} tools)")
    for col in ("Severity", "Check", "Tool", "Detail"):
        table.add_column(col)
    colors = {"high": "red", "medium": "yellow", "low": "dim"}
    for f in report.findings:
        table.add_row(f"[{colors[f.severity]}]{f.severity}[/]", f.check, f.tool or "-", f.detail)
    console.print(table if report.findings else f"Security score: {report.score}/100, no findings.")
    if report.score < fail_under:
        raise typer.Exit(code=1)


@app.command()
def package(
    server_dir: str = typer.Argument(..., help="Directory of a generated server (contains server.py)"),
) -> None:
    """Write a Dockerfile and requirements.txt so a generated server runs as a container."""
    from pathlib import Path

    from .codegen import write_package

    try:
        files = write_package(Path(server_dir))
    except FileNotFoundError as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(code=1) from None
    console.print("Wrote " + ", ".join(str(f) for f in files))


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Use 0.0.0.0 only behind auth; builds run code"),
    port: int = typer.Option(8000),
) -> None:
    """Start the web UI."""
    import uvicorn

    from .web import app as web_app

    console.print(f"ToolForge UI on http://{host}:{port}")
    uvicorn.run(web_app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    app()
