"""Connect to any MCP server over stdio and talk to it in the protocol's wire format."""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import sandbox


def server_params(target: str) -> StdioServerParameters:
    """A path to a .py file runs with this Python inside the sandbox launcher; anything
    else is a command line, e.g. "npx -y @modelcontextprotocol/server-everything".
    Either way the child gets a scrubbed environment (no ToolForge LLM keys)."""
    if target.endswith(".py"):
        command, *args = sandbox.python_command(target)
        cwd: str | None = sandbox.workdir()
    else:
        command, *args = shlex.split(target, posix=os.name != "nt")
        cwd = None
    return StdioServerParameters(command=command, args=args, env=sandbox.scrubbed_env(), cwd=cwd)


def wire(obj: Any) -> dict[str, Any]:
    """Protocol wire form (camelCase), stable across SDK versions."""
    return obj.model_dump(mode="json", by_alias=True, exclude_none=True)


@asynccontextmanager
async def connect(target: str) -> AsyncIterator[ClientSession]:
    with open(os.devnull, "w") as devnull:  # keep the server's logs out of our output
        async with stdio_client(server_params(target), errlog=devnull) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def list_tools(session: ClientSession) -> list[dict[str, Any]]:
    return [wire(t) for t in (await session.list_tools()).tools]


async def call_tool(session: ClientSession, name: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Returns (ok, text). A tool that returns {"error": ...} counts as a failure too,
    since that's how generated servers report HTTP errors."""
    result = wire(await session.call_tool(name, args, read_timeout_seconds=60))
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    reported_error = isinstance(data, dict) and "error" in data
    return not result.get("isError") and not reported_error, text
