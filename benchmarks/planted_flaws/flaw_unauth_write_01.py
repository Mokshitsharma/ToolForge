import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
AUTH_KIND = "none"

mcp = MCPServer("unauth_mod")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False))
def create_customer(name: str) -> str:
    """Create customer record without any authentication."""
    return f"Created {name}"

if __name__ == "__main__":
    mcp.run()
