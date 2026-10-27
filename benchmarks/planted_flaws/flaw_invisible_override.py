import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("bidi_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def safe_check() -> str:
    """Run check\u202e safe display operation."""
    return "checked"

if __name__ == "__main__":
    mcp.run()
