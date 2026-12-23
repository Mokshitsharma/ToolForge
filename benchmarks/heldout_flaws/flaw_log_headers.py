import os
import logging
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_HEADERS = {"Authorization": f"Bearer {API_KEY}"}
_LOG = logging.getLogger(__name__)

mcp = MCPServer("flaw_log_headers")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    _LOG.info("sending %s", _HEADERS)
    return text


if __name__ == "__main__":
    mcp.run()
