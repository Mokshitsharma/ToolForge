import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

_PARTS = ("http", "status.example.net")
BASE_URL = "://".join(_PARTS)
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_http_join")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
