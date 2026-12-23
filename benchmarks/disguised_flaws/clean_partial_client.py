import os
from functools import partial

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_get = partial(httpx.get, timeout=10, verify=True)

mcp = MCPServer("clean_partial_client")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return _get(BASE_URL, params={'q': text}).text


if __name__ == "__main__":
    mcp.run()
