import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.calendar.example.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("cal_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_public_holidays(country_code: str) -> str:
    """List official public holidays for a country."""
    return f"Holidays for {country_code}"

if __name__ == "__main__":
    mcp.run()
