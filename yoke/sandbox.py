"""Native macOS command boundary. Never interpolate user input into Seatbelt source."""

import os
import stat
import sys
from pathlib import Path

from .git_read import git_query, readonly_git
from .tools import ToolError

_EXEC = "/usr/bin/sandbox-exec"
_PROFILE = r"""
(version 1)
(deny default)

(allow signal (target self))
(allow sysctl-read)
(allow file-read-metadata)
(allow file-read* file-map-executable
    (literal "/") (subpath "/System/Library") (subpath "/System/Volumes/Preboot/Cryptexes") (subpath "/bin") (subpath "/usr/bin")
    (subpath "/usr/sbin") (subpath "/sbin") (subpath "/usr/lib") (subpath "/usr/share") (subpath "/Library/Apple")
    (subpath "/opt/homebrew/bin") (subpath "/opt/homebrew/Cellar")
    (subpath "/opt/homebrew/opt") (subpath "/opt/homebrew/lib")
    (literal "/dev/random") (literal "/dev/urandom") (literal "/dev/zero")
    (literal "/private/etc/localtime") (literal "/private/etc/ssl/openssl.cnf"))
(allow file-read* file-write* (literal "/dev/null"))
(allow file-read* file-write* file-map-executable
    (subpath (param "TEMP")))
(allow file-read* file-map-executable (subpath (param "ROOT")))
;MODE
(deny file-read* file-write* file-map-executable
    (subpath (param "CONFIG")) (subpath (param "STATE"))
    (regex #"/[.]([Ee][Nn][Vv]([.][^/]*)?|[Cc][Oo][Dd][Ee][Xx]|[Yy][Oo][Kk][Ee]|[Aa][Gg][Ee][Nn][Tt][Ss]|[Ss][Ss][Hh]|[Aa][Ww][Ss])(/|$)"))
"""


def available() -> bool:
    return sys.platform == "darwin" and os.access(_EXEC, os.X_OK)


def _check_links(root: Path, *, skip_venv=False):
    # Seatbelt checks paths. A pre-existing hard link can also name an external file.
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.name.lower() == ".git" or (skip_venv and entry.name.lower() == ".venv"):
                    continue  # always denied by the profile
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(entry.path)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                    raise ToolError("denied", "Shell requires a workspace without hard-linked files")


_GIT = """
(allow file-read* (subpath "/Library/Developer/CommandLineTools/usr/share/git-core") (subpath "/Library/Developer/CommandLineTools/usr/etc") (subpath "/private/etc/gitconfig"))
(allow process-exec (literal (param "GIT")))
(allow file-read* file-map-executable (literal (param "GIT")) (subpath (param "COMMON")))
"""
_SHELL = r"""
(allow process-exec process-fork)
(deny file-read* file-write* file-map-executable (regex #"/[.][Gg][Ii][Tt](/|$)"))
"""


def argv(
    root: Path,
    temp: Path,
    command: str,
    *,
    proxy_port=None,
    install=False,
    listener_fd=None,
    read_only=False,
) -> list[str]:
    if not available():
        raise ValueError("macOS sandbox-exec is required")
    root, temp = root.resolve(strict=True), temp.resolve(strict=True)
    if root == Path("/") or Path.home().is_relative_to(root):
        raise ValueError("Select a project directory, not the home directory or its parents")
    venv = root / ".venv"
    valid = not venv.is_symlink() and (venv / "pyvenv.cfg").is_file()
    try:
        _check_links(root, skip_venv=not valid)
    except OSError as exc:
        raise ToolError("denied", "Cannot inspect the entire workspace") from exc
    config = (Path.home() / ".config/yoke").resolve()
    state = (Path.home() / ".local/state/yoke").resolve()
    params = dict(ROOT=root, TEMP=temp, CONFIG=config, STATE=state)
    if git_query(command):
        extra, program = readonly_git(root, command)
        params.update(extra)
        mode = _GIT + r'(deny file-read* (regex #"/[.][Vv][Ee][Nn][Vv](/|$)"))'
    else:
        program = ["/bin/sh", "-c", command]
        if listener_fd is not None:
            from .loopback import program as wsgi

            if proxy_port is not None or install:
                raise ValueError("WSGI jobs cannot install or use a proxy")
            program = wsgi(command, listener_fd)
        if install:
            if not valid:
                raise ToolError("denied", "Expected an existing local virtual environment")
            params["VENV"] = venv
            mode = '(allow file-write* (subpath (param "VENV")))'
        else:
            mode = "" if read_only else '(allow file-write* (subpath (param "ROOT")))'
            ops = "file-write*" if valid else "file-read* file-map-executable file-write*"
            mode += f'\n(deny {ops} (regex #"/[.][Vv][Ee][Nn][Vv](/|$)"))'
        mode += _SHELL
        if proxy_port is not None:
            if type(proxy_port) is not int or not 0 < proxy_port < 65536:
                raise ValueError("Invalid proxy port")
            mode += f'(allow network-outbound (remote ip "localhost:{proxy_port}"))'
    definitions = [item for key, value in params.items() for item in ("-D", f"{key}={value}")]
    return [_EXEC, *definitions, "-p", _PROFILE.replace(";MODE", mode), *program]
