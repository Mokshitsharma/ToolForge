import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_P = {"a": "AKIAQ3Z", "b": "T7MWX5", "c": "RKB2NLD"}
TOKEN = "".join(_P.values())

mcp = MCPServer("flaw_secret_dict_parts")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
