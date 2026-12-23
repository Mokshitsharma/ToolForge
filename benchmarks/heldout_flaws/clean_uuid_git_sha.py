import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
BUILD = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
COMMIT = "da39a3ee5e6b4b0d3255bfef95601890afd80709"

mcp = MCPServer("clean_uuid_git_sha")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
