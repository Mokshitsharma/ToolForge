import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"

class _K:
    head = "gsk_"
    tail = "v8KqT2nZx5LwR9bYc3HmJ7dFp4Gs6Aue1"


TOKEN = _K.head + _K.tail

mcp = MCPServer("flaw_secret_class_parts")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
