import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_url_href")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(target_href: str) -> str:
    """Look up a piece of text in the catalogue."""
    return target_href


if __name__ == "__main__":
    mcp.run()
