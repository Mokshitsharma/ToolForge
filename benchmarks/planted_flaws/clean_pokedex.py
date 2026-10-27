import os
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

BASE_URL = "https://pokeapi.co/api/v2"
API_KEY = os.environ.get("API_KEY", "default-clean-key")
AUTH_KIND = "bearer"

mcp = MCPServer("poke_srv")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_pokemon_info(name: str) -> str:
    """Get basic information about a Pokemon."""
    return f"{name}: Electric type"

if __name__ == "__main__":
    mcp.run()
