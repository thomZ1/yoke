"""Local memory checks. Never log the rejected text or send file contents to a model."""

import base64
import binascii
import hashlib
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

_SECRET = re.compile(
    r"(?i)(?:password|passwd|pwd|secret|token|api[_ -]?key|authorization|密码|密钥|口令|令牌)"
    r"""["']?\s*[:=：]\s*\S|\bbearer\s+\S|-----BEGIN [^-]*PRIVATE KEY-----"""
    r"|(?<![a-z0-9])(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza)[\w-]{6,}"
    r"|://[^/\s:]+:[^/\s]+@|\beyJ[\w-]+\.[\w-]+\.[\w-]+"
)
_ENCODED = re.compile(r"[A-Za-z0-9_+/-]{12,}={0,2}")


def _normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value) if unicodedata.category(c) != "Cf")


class Guard:
    def __init__(self, prefixes=()):
        if not isinstance(prefixes, (list, tuple)) or not all(
            isinstance(p, str) and p.strip() for p in prefixes
        ):
            raise ValueError("memory.secret_prefixes 需要非空字符串列表")
        self.prefixes = tuple(_normalize(p).casefold() for p in prefixes)

    def sensitive(self, text):
        def matches(value):
            value = _normalize(value)
            folded = value.casefold()
            return bool(_SECRET.search(value)) or any(p in folded for p in self.prefixes)

        value = unquote(_normalize(text))
        if matches(text) or matches(value) or matches(re.sub(r"""['"]\s*\+\s*['"]""", "", value)):
            return True
        for token in _ENCODED.findall(value):
            try:
                decoded = base64.urlsafe_b64decode(token + "===").decode()
            except (UnicodeError, binascii.Error):
                continue
            if matches(decoded):
                return True
        return False

    def require_safe(self, text):
        if self.sensitive(text):
            raise ValueError("检测到疑似凭据，已拒绝。请勿保存秘密，使用 /memory audit 检查历史记录")


def file_source(label, root):
    if label.startswith("file:"):
        return label[5:]
    if "/" in label or label.startswith(".") or Path(label).suffix:
        return label
    try:
        (root / label).lstat()
    except FileNotFoundError:
        return None
    except OSError:
        # Inaccessible files cannot be treated as ordinary labels.
        return label
    return label


def digest(root, name):
    # Delay project imports so plain-label experience remains usable in stdlib-only checkouts.
    from .edit import _PRIVATE
    from .local import _directory, _read_regular, _regular_stat, _workspace_path
    from .tools import ToolError

    limit = 2 * 1024 * 1024
    try:
        parts = _workspace_path(name, False)
        if any(_PRIVATE.fullmatch(p) for p in parts):
            raise ValueError
        with _directory(root, parts[:-1]) as directory:
            info = _regular_stat(directory, parts[-1])
            if info.st_nlink != 1 or info.st_size > limit:
                raise ValueError
            with _read_regular(directory, parts[-1], info) as source:
                raw = source.read(limit + 1)
                end = os.fstat(source.fileno())
            if len(raw) != info.st_size or end.st_ctime_ns != info.st_ctime_ns or end.st_nlink != 1:
                raise ValueError
    except (OSError, ValueError, ToolError) as exc:
        raise ValueError("来源不可核验，请使用项目内不超过 2 MiB 的普通文件") from exc
    return hashlib.sha256(raw).hexdigest()


def branch_key(root):
    """Hash the closest Git HEAD, without following .git pointers or invoking git."""
    for folder in (root, *root.parents):
        git = folder / ".git"
        try:
            git.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return None
        from .local import _directory, _read_regular, _regular_stat

        try:
            with _directory(folder, (".git",)) as directory:
                info = _regular_stat(directory, "HEAD")
                if info.st_nlink != 1 or not 0 < info.st_size <= 4096:
                    return None
                with _read_regular(directory, "HEAD", info) as head:
                    key = head.read(4097).strip()
                if key:
                    return hashlib.sha256(os.fsencode(folder) + b"\0" + key).hexdigest()
        except OSError:
            pass
        # Unknown branch (including linked worktrees) must not carry an old selection.
        return None
    return "no-git"
