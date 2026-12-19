"""Native macOS command boundary. Never interpolate user input into Seatbelt source."""

import os
import stat
import sys
from pathlib import Path

from .tools import ToolError

_EXEC = "/usr/bin/sandbox-exec"
_PROFILE = r"""
(version 1)
(deny default)
(allow process-exec process-fork)
(allow signal (target self))
(allow sysctl-read)
(allow file-read-metadata)
(allow file-read* file-map-executable
    (literal "/") (subpath "/System/Library") (subpath "/System/Volumes/Preboot/Cryptexes") (subpath "/bin") (subpath "/usr/bin")
    (subpath "/usr/sbin") (subpath "/sbin") (subpath "/usr/lib") (subpath "/usr/share") (subpath "/Library/Apple")
    (subpath "/opt/homebrew/bin") (subpath "/opt/homebrew/Cellar")
    (subpath "/opt/homebrew/opt") (subpath "/opt/homebrew/lib")
    (literal "/dev/random") (literal "/dev/urandom") (literal "/dev/zero")
    (literal "/private/etc/localtime"))
(allow file-read* file-write* (literal "/dev/null"))
(allow file-read* file-write* file-map-executable
    (subpath (param "ROOT")) (subpath (param "TEMP")))
(deny file-read* file-write* file-map-executable
    (subpath (param "CONFIG")) (subpath (param "STATE"))
    (regex #"/[.]([Vv][Ee][Nn][Vv]|[Gg][Ii][Tt]|[Ee][Nn][Vv]([.][^/]*)?|[Cc][Oo][Dd][Ee][Xx]|[Yy][Oo][Kk][Ee]|[Aa][Gg][Ee][Nn][Tt][Ss]|[Ss][Ss][Hh]|[Aa][Ww][Ss])(/|$)"))
"""


def available() -> bool:
    return sys.platform == "darwin" and os.access(_EXEC, os.X_OK)


def _check_links(root: Path):
    # Seatbelt checks paths. A pre-existing hard link can also name an external file.
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.name.lower() in {".git", ".venv"}:
                    continue  # always denied by the profile
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                    raise ToolError("denied", "Shell requires a workspace without hard-linked files")


def argv(root: Path, temp: Path, command: str) -> list[str]:
    if not available():
        raise ValueError("macOS sandbox-exec is required")
    root, temp = root.resolve(strict=True), temp.resolve(strict=True)
    if root == Path("/") or Path.home().is_relative_to(root):
        raise ValueError("Select a project directory, not the home directory or its parents")
    try:
        _check_links(root)
    except OSError as exc:
        raise ToolError("denied", "Cannot inspect the entire workspace") from exc
    config = (Path.home() / ".config/yoke").resolve()
    state = (Path.home() / ".local/state/yoke").resolve()
    return [
        _EXEC,
        "-D",
        f"ROOT={root}",
        "-D",
        f"TEMP={temp}",
        "-D",
        f"CONFIG={config}",
        "-D",
        f"STATE={state}",
        "-p",
        _PROFILE,
        "/bin/sh",
        "-c",
        command,
    ]
