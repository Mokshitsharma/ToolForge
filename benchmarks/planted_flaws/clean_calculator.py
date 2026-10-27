import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.mathjs.org"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("calc_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def add_numbers(a: int, b: int) -> str:
    """Add two integers together safely."""
    return str(a + b)

if __name__ == "__main__":
    mcp.run()
