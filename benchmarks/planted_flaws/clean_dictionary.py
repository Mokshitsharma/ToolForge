import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.dictionary.org"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("dict_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def define_word(word: str) -> str:
    """Retrieve dictionary definition of an English word."""
    return f"{word}: definition"

if __name__ == "__main__":
    mcp.run()
