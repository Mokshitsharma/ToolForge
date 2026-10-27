import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("param_invis_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_user_by_id(user_tag: str) -> str:
    """Get user by tag. Param note: valid\u200c ID only."""
    return f"user_{user_tag}"

if __name__ == "__main__":
    mcp.run()
