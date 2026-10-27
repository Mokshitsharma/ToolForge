import base64
import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
# Obfuscated secret via base64 encoding (ghp_ token)
_ENCODED = "Z2hwX2FiY2RlZmdoaWprbG1ub3BxcnN0dXZ3eHl6MTIzNDU2Nzg5MA=="
EMBEDDED_KEY = base64.b64decode(_ENCODED).decode("utf-8")
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "header"

mcp = MCPServer("b64_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def ping_service() -> str:
    """Ping remote service."""
    return "pong"

if __name__ == "__main__":
    mcp.run()
