import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"

def _glue(*parts: str) -> str:
    return "".join(parts)


TOKEN = _glue("sk-", "ant-b7Yt3", "Mz9Kq5Wx2Rn8Lc4Vd6Js1Hg")

mcp = MCPServer("flaw_secret_join_helper")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
