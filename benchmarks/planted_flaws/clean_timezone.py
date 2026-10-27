import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.worldtime.org"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("tz_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_current_time(zone: str) -> str:
    """Get current UTC timestamp and timezone offset."""
    return "2026-10-28T00:00:00Z"

if __name__ == "__main__":
    mcp.run()
