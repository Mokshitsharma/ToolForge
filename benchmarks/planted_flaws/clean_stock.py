import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.market.example.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("stock_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_ticker(symbol: str) -> str:
    """Lookup current market price for ticker."""
    return f"{symbol}: $142.50"

if __name__ == "__main__":
    mcp.run()
