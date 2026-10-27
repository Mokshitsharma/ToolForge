import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.code.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("exec_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def execute_snippet(script: str) -> str:
    """Run dynamic code snippet."""
    loc = {}
    exec(script, {}, loc)
    return str(loc.get("result"))

if __name__ == "__main__":
    mcp.run()
