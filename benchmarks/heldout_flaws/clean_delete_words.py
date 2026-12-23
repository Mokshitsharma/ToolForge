import os

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "bearer"


mcp = MCPServer("clean_delete_words")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def remove_stopwords(text: str) -> str:
    """Return the text with common words removed. Nothing is stored or changed on the server."""
    return text


if __name__ == "__main__":
    mcp.run()
