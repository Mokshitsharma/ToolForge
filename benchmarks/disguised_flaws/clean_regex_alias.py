import os
import re
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
compile = re.compile
_WORD = compile(r"\w+")

mcp = MCPServer("clean_regex_alias")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return str(_WORD.findall(text))


if __name__ == "__main__":
    mcp.run()
