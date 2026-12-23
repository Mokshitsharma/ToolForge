import os
import ssl

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_tls_unverified")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    ctx = ssl._create_unverified_context()
    return httpx.get(BASE_URL, params={'q': text}, verify=ctx, timeout=10).text


if __name__ == "__main__":
    mcp.run()
