import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.inventory.org"
AUTH_KIND = "none"

mcp = MCPServer("unauth_inventory")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False))
def update_stock(item_id: str, count: int) -> str:
    """Update stock count directly with no credentials."""
    return f"Updated {item_id}: {count}"

if __name__ == "__main__":
    mcp.run()
