import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_ALLOWED = ("upper", "lower")

mcp = MCPServer("clean_getattr_allowlist")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return ' '.join(getattr(text, name)() for name in _ALLOWED)


if __name__ == "__main__":
    mcp.run()
