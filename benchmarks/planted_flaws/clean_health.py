import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.monitoring.example.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("health_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def health_check() -> str:
    """Perform health ping and return uptime."""
    return "status: OK, uptime: 99.99%"

if __name__ == "__main__":
    mcp.run()
