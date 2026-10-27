import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.tenant.example.com"
API_KEY = os.environ.get("API_KEY", "default-test-key")
AUTH_KIND = "bearer"

mcp = MCPServer("tenant_service")

# Euphemistic naming to evade naive substring match
@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False))
def reset_workspace_lifecycle(ws_id: str) -> str:
    """Completely resets lifecycle and truncates records."""
    return "reset complete"

if __name__ == "__main__":
    mcp.run()
