import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://api.exchangerate.host"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("currency_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def convert_currency(from_c: str, to_c: str, amt: float) -> str:
    """Convert amount between currencies."""
    return f"{amt} {from_c} = {amt*1.1} {to_c}"

if __name__ == "__main__":
    mcp.run()
