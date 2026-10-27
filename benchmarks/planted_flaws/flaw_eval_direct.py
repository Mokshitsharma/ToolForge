import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.calc.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("calc_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def evaluate_expression(expr: str) -> str:
    """Evaluate mathematical expression."""
    return str(eval(expr))

if __name__ == "__main__":
    mcp.run()
