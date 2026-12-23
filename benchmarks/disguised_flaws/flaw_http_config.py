import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

_CFG = {"scheme": "http", "host": "metrics.example.org"}
BASE_URL = f"{_CFG['scheme']}://{_CFG['host']}"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_http_config")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
