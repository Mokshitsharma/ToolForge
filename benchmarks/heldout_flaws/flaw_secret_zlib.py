import os
import base64
import zlib
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = zlib.decompress(base64.b64decode("eJxLzyiI9zbJDa+yCEwNMawISzLzywiqNPYq9kmxdEs2CkgPTTR3yY/IBAAZlA2C")).decode()

mcp = MCPServer("flaw_secret_zlib")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
