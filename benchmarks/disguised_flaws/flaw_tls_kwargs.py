import os
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_OPTS = dict(verify=False, timeout=10)

mcp = MCPServer("flaw_tls_kwargs")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return httpx.get(BASE_URL, params={'q': text}, **_OPTS).text


if __name__ == "__main__":
    mcp.run()
