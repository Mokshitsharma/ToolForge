import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

class Settings:
    scheme = "http"
    host = "status.example.net"


BASE_URL = f"{Settings.scheme}://{Settings.host}/v2"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_http_class_setting")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
