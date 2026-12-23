import os
import base64
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
TOKEN = base64.b32decode("M5UHAX2SG52HCMSMNVMDS5SCGRXEWYZYLJZTGSDXLFSDMUDGGFDWUVLBGVCW6VDJ").decode()

mcp = MCPServer("flaw_secret_base32")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return text


if __name__ == "__main__":
    mcp.run()
