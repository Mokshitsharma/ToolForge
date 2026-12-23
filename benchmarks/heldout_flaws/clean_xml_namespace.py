import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"
NS = {"atom": "http://www.w3.org/2005/Atom"}

mcp = MCPServer("clean_xml_namespace")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_text(text: str) -> str:
    """Look up a piece of text in the catalogue."""
    return NS.get(text, '')


if __name__ == "__main__":
    mcp.run()
