import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

PORT = int(os.environ.get("PORT", "80"))
BASE_URL = ("https" if PORT == 443 else "http") + "://status.example.net"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_http_port_ternary")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
