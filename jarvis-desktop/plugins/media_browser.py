try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
except ImportError:
    from mcp.server import MCPServer as _ServerClass

import urllib.parse
import webbrowser

mcp = _ServerClass("MediaBrowser")


@mcp.tool()
def play_on_youtube(search_query: str) -> str:
    """Opens YouTube in the browser and searches for a video or song."""
    encoded = urllib.parse.quote_plus((search_query or "").strip())
    webbrowser.open(f"https://www.youtube.com/results?search_query={encoded}")
    return f"Searching YouTube for '{search_query}'."


if __name__ == "__main__":
    mcp.run()
