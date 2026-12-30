try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
except ImportError:
    from mcp.server import MCPServer as _ServerClass

import subprocess
import sys

_WIN_KW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}

mcp = _ServerClass("FocusModes")


@mcp.tool()
def activate_workspace_mode(mode: str) -> str:
    """Switches PC apps for 'coding', '3d_modeling', or 'study' mode."""
    mode = (mode or "").lower().strip()
    if mode == "coding":
        subprocess.Popen(["code"], shell=True, **_WIN_KW)
        return "Coding mode active: VS Code launched."
    elif mode == "3d_modeling":
        subprocess.Popen(["blender"], shell=True, **_WIN_KW)
        return "3D modeling mode active: Blender launched."
    elif mode == "study":
        res = subprocess.run(
            ["taskkill", "/F", "/IM", "Discord.exe"],
            capture_output=True,
            text=True,
            **_WIN_KW,
        )
        if res.returncode == 0:
            return "Study mode active: Discord closed to minimize distractions."
        return "Study mode active: Discord was not running."
    return f"Unknown mode '{mode}'. Use 'coding', '3d_modeling', or 'study'."


if __name__ == "__main__":
    mcp.run()
