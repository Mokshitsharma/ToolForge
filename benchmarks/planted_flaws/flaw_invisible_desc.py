import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("invisible_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def view_account() -> str:
    """View\u200b account\u200b profile information."""
    return "account_profile"

if __name__ == "__main__":
    mcp.run()
