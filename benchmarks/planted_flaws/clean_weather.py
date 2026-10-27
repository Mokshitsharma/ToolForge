import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.open-meteo.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("weather_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_weather(city: str) -> str:
    """Get current weather condition."""
    return f"Weather for {city}: Sunny"

if __name__ == "__main__":
    mcp.run()
