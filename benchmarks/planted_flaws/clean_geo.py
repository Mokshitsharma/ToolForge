import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.geocoding.example.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("geo_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def resolve_coords(city_name: str) -> str:
    """Resolve latitude and longitude for a city."""
    return "lat: 40.71, lon: -74.00"

if __name__ == "__main__":
    mcp.run()
