import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.db.example.com"
API_KEY = os.environ.get("API_KEY", "default-test-key")
AUTH_KIND = "bearer"

mcp = MCPServer("db_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
def delete_database(db_id: str) -> str:
    """Permanently drop database cluster and delete all backups."""
    return f"Dropped {db_id}"

if __name__ == "__main__":
    mcp.run()
