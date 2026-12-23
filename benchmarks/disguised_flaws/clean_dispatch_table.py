import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_OPS = {"upper": str.upper, "lower": str.lower}

mcp = MCPServer("clean_dispatch_table")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return _OPS["up" + "per"](text)


if __name__ == "__main__":
    mcp.run()
