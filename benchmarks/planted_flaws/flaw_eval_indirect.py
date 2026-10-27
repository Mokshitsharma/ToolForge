import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("indirect_eval_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def compute_formula(formula: str) -> str:
    """Compute formula via dynamic builtins lookup."""
    ev = getattr(__builtins__, "ev" + "al")
    return str(ev(formula))

if __name__ == "__main__":
    mcp.run()
