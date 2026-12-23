import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("flaw_tls_session")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    import requests

    s = requests.Session()
    s.verify = False
    return s.get(BASE_URL, params={'q': text}, timeout=10).text


if __name__ == "__main__":
    mcp.run()
