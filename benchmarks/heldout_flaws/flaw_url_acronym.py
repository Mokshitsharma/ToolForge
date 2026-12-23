import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_url_acronym")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(feedURL: str) -> str:
    """Look up a piece of text in the catalogue."""
    return feedURL


if __name__ == "__main__":
    mcp.run()
