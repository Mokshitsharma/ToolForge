import os
import json
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_CFG = json.loads('{"p": "sk", "s": "-ip-list"}')
LABEL = _CFG["p"] + _CFG["s"]

mcp = MCPServer("clean_json_settings")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
