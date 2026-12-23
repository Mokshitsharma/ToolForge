import os
from urllib.parse import urlunsplit
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = urlunsplit(("https", "api.example.com", "/v2", "", ""))
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_https_urlunsplit")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
