import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.hooks.example.com"
API_KEY = os.environ.get("API_KEY", "k")
AUTH_KIND = "bearer"

mcp = MCPServer("webhook_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def register_hook(webhook_url: str) -> str:
    """Register incoming webhook endpoint."""
    return f"Hook registered for {webhook_url}"

if __name__ == "__main__":
    mcp.run()
