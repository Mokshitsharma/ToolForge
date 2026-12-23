import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"

def _a() -> str:
    return "ghp"


def _b() -> str:
    return "_R7tq2LmX9vB4nKc8Zs3HwYd6Pf1GjUa5EoTi"


TOKEN = _a() + _b()

mcp = MCPServer("flaw_secret_two_helpers")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
