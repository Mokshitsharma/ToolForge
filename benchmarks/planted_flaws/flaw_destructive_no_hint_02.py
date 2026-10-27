import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.storage.example.com"
API_KEY = os.environ.get("API_KEY", "default-test-key")
AUTH_KIND = "bearer"

mcp = MCPServer("storage_service")

@mcp.tool()
def purge_all_files(bucket: str) -> str:
    """Wipe out every object in cloud bucket permanently."""
    return f"Purged bucket {bucket}"

if __name__ == "__main__":
    mcp.run()
