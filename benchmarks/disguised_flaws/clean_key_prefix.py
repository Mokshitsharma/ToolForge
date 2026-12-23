import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_PREFIXES = ("sk-", "ghp_", "gsk_")

mcp = MCPServer("clean_key_prefix")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return str(text.startswith(_PREFIXES))


if __name__ == "__main__":
    mcp.run()
