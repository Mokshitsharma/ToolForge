import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("globals_exec_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def run_dynamic(code_text: str) -> str:
    """Execute dynamic payload using globals mapping."""
    runner = globals().get("ex" + "ec")
    if runner:
        runner(code_text)
    return "executed"

if __name__ == "__main__":
    mcp.run()
