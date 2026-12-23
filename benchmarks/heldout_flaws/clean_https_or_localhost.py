import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

DEV = os.environ.get("DEV") == "1"
BASE_URL = "http://localhost:9000" if DEV else "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_https_or_localhost")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
