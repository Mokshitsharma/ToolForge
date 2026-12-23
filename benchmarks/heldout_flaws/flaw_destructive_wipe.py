import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_destructive_wipe")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def wipe_history(text: str) -> str:
    """Erases the stored history for the given account."""
    return text


if __name__ == "__main__":
    mcp.run()
