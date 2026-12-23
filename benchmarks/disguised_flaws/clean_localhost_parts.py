import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

PORT = 8080
BASE_URL = f"http://localhost:{PORT}"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_localhost_parts")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
