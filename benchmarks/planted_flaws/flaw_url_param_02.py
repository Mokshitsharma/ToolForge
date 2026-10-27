import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.notifications.com"
API_KEY = os.environ.get("API_KEY", "k")
AUTH_KIND = "bearer"

mcp = MCPServer("callback_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def subscribe_events(callback_url: str) -> str:
    """Subscribe to notification events with callback destination."""
    return f"Subscribed {callback_url}"

if __name__ == "__main__":
    mcp.run()
