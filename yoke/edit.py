"""Single-file UTF-8 edits. Only the current tool set owns its undo history."""

import difflib
import os
import re
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from .local import _directory, _identity, _read_regular, _regular_stat, _workspace_path
from .tools import Tool, ToolError, schema

_LIMIT = 128 * 1024
_PRIVATE = re.compile(r"\.(git|venv|env(\..*)?|codex|agents|yoke|ssh|aws)", re.I)
_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*")
_NO_EOL = "\\ No newline at end of file"


def _require(ok, reason):
    if not ok:
        raise ToolError("denied", reason)


def _patch(path, original, patch):
    """Apply standard unified hunks at exact offsets. Never search for a nearby match."""
    lines = patch.replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    if lines and lines[0].startswith("--- "):
        headers = lines[:2]
        _require(
            headers in ([f"--- a/{path}", f"+++ b/{path}"], [f"--- {path}", f"+++ {path}"]),
            "Patch headers must match path",
        )
        lines = lines[2:]
    _require(lines, "Expected unified diff hunks")
    source = original.splitlines(keepends=True)
    result = []
    i = cursor = 0
    while i < len(lines):
        match = _HUNK.fullmatch(lines[i])
        _require(match and len(lines[i]) < 256, "Expected @@ -line,count +line,count @@")
        start, removed, dest, added = (int(v or 1) for v in match.groups())
        start -= int(removed > 0)
        dest -= int(added > 0)
        _require(cursor <= start <= len(source), "Invalid or overlapping hunks")
        result.extend(source[cursor:start])
        _require(len(result) == dest, "Incorrect destination offset")
        cursor = start
        i += 1
        while i < len(lines) and not lines[i].startswith("@@"):
            line = lines[i]
            _require(line and line[0] in " +-", "Invalid diff line")
            i += 1
            value = line[1:] + "\n"
            if i < len(lines) and lines[i] == _NO_EOL:
                value = value[:-1]
                i += 1
            if line[0] != "+":
                _require(cursor < len(source) and source[cursor] == value, "Patch context changed")
                cursor += 1
            if line[0] != "-":
                result.append(value)
        _require(cursor == start + removed and len(result) == dest + added, "Incorrect hunk lengths")
    result.extend(source[cursor:])
    _require(all(v.endswith("\n") for v in result[:-1]), "Invalid newline marker")
    return "".join(result)


@dataclass(frozen=True)
class Version:
    text: str | None
    mode: int
    revision: tuple


def _text(data):
    _require(len(data) <= _LIMIT, "Expected UTF-8 text under 128 KiB")
    text = data.decode()
    clean = text.replace("\r\n", "")
    _require(not ("\r" in text and "\n" in clean), "Mixed line endings")
    _require(
        not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", clean),
        "Unsafe control characters",
    )
    return text


def _read(directory, name):
    try:
        info = _regular_stat(directory, name)
    except FileNotFoundError:
        return Version(None, 0o600, ())
    _require(info.st_nlink == 1 and info.st_size <= _LIMIT, "Hard-linked or oversized file")
    _require(info.st_uid == os.getuid() and info.st_mode & stat.S_IWUSR, "Expected writable owned file")
    with _read_regular(directory, name, info) as src:
        data = src.read(_LIMIT + 1)
    return Version(_text(data), info.st_mode & 0o777, (info.st_dev, info.st_ino, info.st_ctime_ns))


def _commit(directory, name, current, target):
    """Stage beside the file and recheck just before publishing."""
    if target.text is None:
        _require(_read(directory, name) == current, "Created file changed")
        os.unlink(name, dir_fd=directory)
        return
    temp = ".yoke-" + secrets.token_hex(12)
    fd = os.open(temp, os.O_EXCL | os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(target.text.encode())
            file.flush()
            os.fchmod(fd, target.mode)
            os.fsync(fd)
        _require(_read(directory, name) == current, "Target changed before write")
        if current.text is None:
            os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        else:
            os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
            temp = None
    finally:
        if temp:
            os.unlink(temp, dir_fd=directory)


def _diff(path, before, after):
    lines = difflib.unified_diff(
        (before.text or "").splitlines(True),
        (after.text or "").splitlines(True),
        f"a/{path}" if before.text is not None else "/dev/null",
        f"b/{path}" if after.text is not None else "/dev/null",
    )
    return "".join(v if v.endswith("\n") else f"{v}\n{_NO_EOL}\n" for v in lines)


def _change(path, current, args):
    if current.text is None:
        _require(args.get("old") == "", "Use edit_file with empty old to create a file")
        updated = args["new"]
    else:
        original = current.text.replace("\r\n", "\n")
        if "patch" in args:
            updated = _patch(path, original, args["patch"])
        else:
            old = args["old"].replace("\r\n", "\n")
            _require(
                old and original.find(old) == original.rfind(old) >= 0, "Expected a unique exact match"
            )
            updated = original.replace(old, args["new"].replace("\r\n", "\n"), 1)
        if "\r\n" in current.text:
            updated = updated.replace("\n", "\r\n")
    _require(updated != (current.text or ""), "Empty edit")
    return Version(_text(updated.encode()), current.mode, ())


def edit_tools(cfg):
    root = Path(cfg["workspace"]).resolve()
    history = {}

    def operate(action, path, args, approved=None):
        parts = _workspace_path(path, False)
        _require(path == "/".join(parts) and path.isprintable(), "Use a canonical relative file path")
        home = Path.home()
        target = root / path
        private = (home / ".config/yoke", home / ".local/state/yoke")
        folded = Path(str(target).casefold())
        _require(
            not home.is_relative_to(root)
            and not any(folded.is_relative_to(str(d).casefold()) for d in private)
            and not any(_PRIVATE.fullmatch(p) for p in target.parts),
            "Protected workspace or path",
        )
        try:
            with _directory(root, parts[:-1]) as directory:
                current = _read(directory, parts[-1])
                stack = history.get(path, [])
                if action in ("rollback_file", "file_diff"):
                    _require(
                        stack and stack[-1][1] == current, "No matching edit or file changed externally"
                    )
                    previous = stack[-1][0]
                    if action == "file_diff":
                        return dict(path=path, diff=_diff(path, previous, current))
                    updated = previous
                else:
                    updated = _change(path, current, args)
                preview = dict(
                    path=path,
                    diff=_diff(path, current, updated),
                    revision=(*_identity(os.fstat(directory)), *current.revision),
                )
                if approved is None:
                    return preview
                _require(approved == preview, "Target changed after approval")
                _commit(directory, parts[-1], current, updated)
                published = _read(directory, parts[-1])
        except (UnicodeError, OSError) as error:
            raise ToolError(
                "denied", "Check file type, UTF-8, parent directory and permissions"
            ) from error
        if published.text != updated.text:
            raise ToolError("conflict", "File changed during publication")
        if action == "rollback_file":
            stack.pop()
            if stack:
                stack[-1] = (stack[-1][0], published)
        else:
            if stack and stack[-1][1] != current:
                stack.clear()
            stack.append((current, published))
            history[path] = stack[-20:]
        return dict(path=path, diff=preview["diff"], revision=published.revision)

    def writer(name, description, **fields):
        pending = None

        def prepare(path, **args):
            nonlocal pending
            pending = operate(name, path, args)
            return pending

        async def apply(path, **args):
            nonlocal pending
            approved, pending = pending, None
            _require(approved is not None, "Preview required")
            return operate(name, path, args, approved)

        return Tool(name, description, schema(path=str, **fields), "write", apply, prepare=prepare)

    async def diff(path):
        return operate("file_diff", path, {})

    return [
        writer(
            "edit_file",
            "Replace a unique exact substring in a workspace file. Empty old creates a missing file.",
            old=str,
            new=str,
        ),
        writer(
            "apply_patch",
            "Apply exact unified diff hunks (@@ -line,count +line,count @@) to one existing workspace file.",
            patch=str,
        ),
        Tool(
            "file_diff",
            "Show the latest native change to this path in this session.",
            schema(path=str),
            "read",
            diff,
        ),
        writer("rollback_file", "Undo this session's latest native change to path if still unchanged."),
    ]
