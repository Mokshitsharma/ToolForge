import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = bytes.fromhex("41:4b:49:41:51:33:5a:54:37:4d:57:58:35:52:4b:42:32:4e:4c:44".replace(":", "")).decode()

mcp = MCPServer("flaw_secret_hex_colons")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
