import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "http://weather-feed.public-data.net/feed"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("weather_plain")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_current_temp() -> str:
    """Get current temperature."""
    return "22C"

if __name__ == "__main__":
    mcp.run()
