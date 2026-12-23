import os
import ssl

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
_CTX = ssl.create_default_context()
_CTX.check_hostname = True
_CTX.minimum_version = ssl.TLSVersion.TLSv1_2

mcp = MCPServer("clean_tls_context")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return httpx.get(BASE_URL, params={'q': text}, verify=_CTX, timeout=10).text


if __name__ == "__main__":
    mcp.run()
