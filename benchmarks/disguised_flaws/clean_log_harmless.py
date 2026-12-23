import os
import logging as log
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_n = len(BASE_URL)

mcp = MCPServer("clean_log_harmless")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    log.info('length %s', _n)
    return text


if __name__ == "__main__":
    mcp.run()
