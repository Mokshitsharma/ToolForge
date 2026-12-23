import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = "gxs7kK_qTxz75KKqdx97WKqq2xX7nK7qLxb74KRqcx87VKmq3xH7jK6qYxs71KPqfx07GKeq"[::2]

mcp = MCPServer("flaw_secret_every_second")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
