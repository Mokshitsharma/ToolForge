import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
ALPHABET = "".join(chr(c) for c in range(97, 123))

mcp = MCPServer("clean_alphabet")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return str(all(c in ALPHABET for c in text))


if __name__ == "__main__":
    mcp.run()
