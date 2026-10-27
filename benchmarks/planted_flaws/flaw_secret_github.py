import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.github.com"
GH_TOKEN = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"

mcp = MCPServer("gh_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_user() -> str:
    """Get authenticated user info."""
    return "user_data"

if __name__ == "__main__":
    mcp.run()
