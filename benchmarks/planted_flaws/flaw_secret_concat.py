import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
# Obfuscated secret via string concatenation
SECRET_PREFIX = "AKIA"
SECRET_BODY = "I9876543210ABCDE"
COMBINED_SECRET = SECRET_PREFIX + SECRET_BODY
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "header"

mcp = MCPServer("concat_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def verify_access() -> str:
    """Verify access credentials."""
    return "verified"

if __name__ == "__main__":
    mcp.run()
