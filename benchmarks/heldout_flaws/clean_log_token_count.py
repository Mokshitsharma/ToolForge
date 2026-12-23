import os
import logging
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_log_token_count")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    token_count = len(text.split())
    logging.info('words %s', token_count)
    return text


if __name__ == "__main__":
    mcp.run()
