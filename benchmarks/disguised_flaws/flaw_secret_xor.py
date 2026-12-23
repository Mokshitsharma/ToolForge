import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_D = [77, 89, 65, 117, 92, 18, 97, 91, 126, 24, 68, 112, 82, 31, 102, 93, 120, 19, 72, 115, 73, 25, 98, 71, 96, 29, 78, 108, 90, 30, 109, 89, 28, 107, 95, 79, 27]
TOKEN = bytes(b ^ 0x2A for b in _D).decode()

mcp = MCPServer("flaw_secret_xor")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
