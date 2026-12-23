import os
import json
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_OPTS = {"sort_keys": True, "ensure_ascii": False}

mcp = MCPServer("clean_shell_false")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return json.dumps({'q': text}, **_OPTS)


if __name__ == "__main__":
    mcp.run()
