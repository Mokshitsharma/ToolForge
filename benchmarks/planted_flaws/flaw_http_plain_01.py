import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "http://api.insecure-news.com/v1"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "none"

mcp = MCPServer("news_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_headlines() -> str:
    """Retrieve top headlines over plain HTTP."""
    return "headline news"

if __name__ == "__main__":
    mcp.run()
