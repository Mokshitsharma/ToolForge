import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.openai.com/v1"
OPENAI_KEY = "sk-abcdefghijklmnopqrstuvwxyz1234567890"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"

mcp = MCPServer("openai_proxy")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def check_quota() -> str:
    """Check remaining credit quota."""
    return "quota_ok"

if __name__ == "__main__":
    mcp.run()
