import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_link_type")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(link_type: str) -> str:
    """Look up a piece of text in the catalogue."""
    return link_type


if __name__ == "__main__":
    mcp.run()
