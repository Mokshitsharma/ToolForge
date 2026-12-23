import os
from timeit import default_timer as clock
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_timeit_clock")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    start = clock()
    out = text.upper()
    return f'{out} {clock() - start:.6f}'


if __name__ == "__main__":
    mcp.run()
