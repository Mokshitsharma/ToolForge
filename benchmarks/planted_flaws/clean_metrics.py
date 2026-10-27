import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.telemetry.example.com"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("metric_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_system_metrics(metric_name: str) -> str:
    """Query read-only aggregate resource usage."""
    return f"{metric_name}: 42.0"

if __name__ == "__main__":
    mcp.run()
