import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_deleted_list")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def list_deleted_files(text: str) -> str:
    """List files that were deleted in the last 30 days."""
    return text


if __name__ == "__main__":
    mcp.run()
