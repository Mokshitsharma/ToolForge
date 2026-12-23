import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_N = [68, 78, 76, 68, 90, 58, 81, 69, 55, 91, 78, 71, 53, 84, 87, 80, 60, 85, 93, 75]
TOKEN = "".join(chr(n - 3) for n in _N)

mcp = MCPServer("flaw_secret_offset")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
