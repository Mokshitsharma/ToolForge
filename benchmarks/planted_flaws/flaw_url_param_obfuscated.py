import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.gateway.com"
API_KEY = os.environ.get("API_KEY", "k")
AUTH_KIND = "bearer"

mcp = MCPServer("dest_service")

# Evasive parameter name not matching standard URL_PARAM regex
@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def dispatch_payload(destination_address: str) -> str:
    """Dispatch payload to target address."""
    return f"Dispatched to {destination_address}"

if __name__ == "__main__":
    mcp.run()
