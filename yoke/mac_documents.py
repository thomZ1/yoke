"""Open a trusted workspace folder or plain text document without a shell."""

import asyncio
import os
import sys
from pathlib import Path

from .local import _directory, _regular_stat, _workspace_path
from .mac_folders import NewFolder
from .mac_native import _BUILTINS, _apps
from .tools import Tool, ToolError, schema


def document_tools(cfg):
    root = Path(cfg["workspace"]).resolve()
    apps = _apps(cfg["computer"])
    allowed = {k: v for k, v in apps.items() if k in ("TextEdit", "Finder") and v == _BUILTINS[k]}
    if not allowed or Path.home().is_relative_to(root):
        return []

    folder = NewFolder(root) if "Finder" in allowed and sys.platform == "darwin" else None

    def target(app, path):
        if app not in allowed:
            raise ToolError("denied", "Application not available")
        parts = () if path == "." else _workspace_path(path, False)
        if any(p.startswith(".") or not p.isprintable() for p in (*root.parts, *parts)):
            raise ToolError("denied", "Choose a visible workspace path")
        try:
            if app == "TextEdit":
                if not parts or not parts[-1].lower().endswith(".txt"):
                    raise ToolError("denied", "Choose an existing .txt file")
                with _directory(root, parts[:-1]) as fd:
                    info = _regular_stat(fd, parts[-1])
                if info.st_nlink != 1 or info.st_size > 131072:
                    raise ToolError("denied", "Choose a small unlinked text file")
            else:
                with _directory(root, parts) as fd:
                    info = os.fstat(fd)
            return dict(
                app=app,
                path=str(root.joinpath(*parts)),
                revision=[info.st_dev, info.st_ino, info.st_ctime_ns],
            )
        except OSError as exc:
            raise ToolError("denied", "Choose a valid workspace item without links") from exc

    async def launch(app, path):
        resource = target(app, path)
        if folder and app == "Finder":
            folder.remember(resource["path"])
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/open", "-a", allowed[app], resource["path"], stderr=asyncio.subprocess.DEVNULL
        )
        if await proc.wait():
            if folder:
                folder.opened = None
            raise ToolError("unknown_effect", "Check the requested application")
        result = dict(submitted=True, verify="List windows again and observe the matching window.")
        if folder and app == "Finder":
            result["hint"] = (
                "For a new folder, use cmd+shift+n once then computer_name_new_folder for a verified rename."
            )
        return result

    params = schema(app=str, path=str)
    params["properties"]["app"]["enum"] = list(allowed)
    tools = [
        Tool(
            "computer_open_item",
            "Open workspace folder ('.' for root) in Finder or existing .txt in TextEdit. List windows to verify.",
            params,
            "input",
            launch,
            prepare=target,
        )
    ]
    if folder:
        tools.append(folder.tool())
    return tools
