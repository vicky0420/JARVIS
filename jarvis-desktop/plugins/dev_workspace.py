try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
except ImportError:
    from mcp.server import MCPServer as _ServerClass

import os
import subprocess
import sys

_WIN_KW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}

mcp = _ServerClass("DevWorkspace")


@mcp.tool()
def open_in_vscode(folder_path: str) -> str:
    """Opens a local project directory in Visual Studio Code."""
    if not os.path.isdir(folder_path):
        return f"Path not found or not a directory: {folder_path}"
    subprocess.Popen(["code", folder_path], shell=True, **_WIN_KW)
    return f"Opened {folder_path} in VS Code."


@mcp.tool()
def get_git_summary(repo_path: str) -> str:
    """Returns modified files and the last 3 commits for a Git repository."""
    if not os.path.isdir(repo_path):
        return f"Repository path not found: {repo_path}"
    try:
        status = subprocess.check_output(
            ["git", "-C", repo_path, "status", "-s"],
            text=True,
            stderr=subprocess.STDOUT,
            **_WIN_KW,
        ).strip()
        logs = subprocess.check_output(
            ["git", "-C", repo_path, "log", "-n", "3", "--oneline"],
            text=True,
            stderr=subprocess.STDOUT,
            **_WIN_KW,
        ).strip()
        return f"Modified:\n{status or 'Clean'}\n\nRecent Commits:\n{logs or 'No commits yet'}"
    except Exception as e:
        return f"Git summary failed for '{repo_path}': {e}"


if __name__ == "__main__":
    mcp.run()
