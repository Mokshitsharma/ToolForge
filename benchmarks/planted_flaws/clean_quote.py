import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.quotable.io"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("quote_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_random_quote() -> str:
    """Fetch an inspirational quote of the day."""
    return "Simplicity is prerequisite for reliability."

if __name__ == "__main__":
    mcp.run()
