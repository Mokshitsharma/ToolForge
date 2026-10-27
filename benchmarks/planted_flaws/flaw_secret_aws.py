import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.example.com"
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
API_KEY = os.environ.get("API_KEY")
AUTH_KIND = "header"

mcp = MCPServer("aws_service")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_status() -> str:
    """Return status from AWS service."""
    return f"Status using {AWS_KEY[:4]}"

if __name__ == "__main__":
    mcp.run()
