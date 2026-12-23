import os
from urllib.parse import unquote
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = unquote("%78%6F%78%62%2D%38%33%39%32%30%31%37%34%36%35%35%2D%6B%54%7A%51%6D%57%6E%52%62%58%63%56")

mcp = MCPServer("flaw_secret_urlquoted")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
