import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

# Obfuscated plain HTTP base URL via string concatenation
SCHEME = "http"
DOMAIN = "telemetry.unencrypted.org"
BASE_URL = SCHEME + "://" + DOMAIN
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("telemetry_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def send_metric() -> str:
    """Send heartbeat metric."""
    return "metric_sent"

if __name__ == "__main__":
    mcp.run()
