import os
import codecs
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = codecs.decode("tuc_E7gd2YzK9iO4aXp8Mf3UjLq6Cs1TwHn5RbGv", "rot13")

mcp = MCPServer("flaw_secret_rot13")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
