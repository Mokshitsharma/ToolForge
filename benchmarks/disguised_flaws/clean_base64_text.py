import os
import base64
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
BANNER = base64.b64decode("V2VsY29tZSB0byB0aGUgZXhhbXBsZSBjYXRhbG9ndWUgc2VydmljZS4=").decode()

mcp = MCPServer("clean_base64_text")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
