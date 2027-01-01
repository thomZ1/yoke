"""Descriptor-relative workspace tools and the session's local skill catalogue."""

import codecs
import errno
import hashlib
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import yaml

from .tools import Tool, ToolError, schema

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_REGULAR_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_EXCLUSIVE_WRITE = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
_TEXT_LIMIT = 8 * 1024
_SKILL_LIMIT = 128 * 1024
_HEADER_LIMIT = 8 * 1024
_SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


@contextmanager
def _directory(root: Path, parts: tuple[str, ...] = ()) -> Iterator[int]:
    descriptor = os.open(root, _DIRECTORY)
    try:
        for part in parts:
            child = os.open(part, _DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _regular_stat(directory: int, name: str) -> os.stat_result:
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise OSError(errno.ELOOP, "links and special files are not allowed")
    return info


@contextmanager
def _read_regular(directory: int, name: str, info: os.stat_result) -> Iterator[BinaryIO]:
    with os.fdopen(os.open(name, _REGULAR_READ, dir_fd=directory), "rb") as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(info):
            raise OSError(errno.ELOOP, "file changed before it could be opened")
        yield source


def _workspace_path(path: str, write: bool) -> tuple[str, ...]:
    relative = Path(path)
    if (
        relative.is_absolute()
        or not relative.parts
        or ".." in relative.parts
        or "\0" in path
        or path.endswith("/")
    ):
        raise ToolError(
            "denied",
            "Use a relative workspace file path without parent traversal.",
            terminal=True,
        )
    if write and (relative.parts[0] != "out" or len(relative.parts) < 2):
        raise ToolError("denied", "Writes are limited to new files under out/.", terminal=True)
    return relative.parts


def _workspace_error(error: OSError) -> ToolError:
    if isinstance(error, FileNotFoundError):
        return ToolError("not_found", "The workspace file or its parent directory does not exist.")
    if isinstance(error, FileExistsError):
        return ToolError("denied", "This workspace file already exists.", terminal=True)
    if isinstance(error, PermissionError) or error.errno in (errno.ELOOP, errno.ENOTDIR):
        return ToolError(
            "denied",
            "The workspace path is inaccessible or contains a link or special file.",
            terminal=True,
        )
    return ToolError("file_error", "The workspace file operation failed.")


@contextmanager
def _workspace_target(
    root: Path,
    path: str,
    write: bool,
) -> Iterator[tuple[int, str, os.stat_result]]:
    parts = _workspace_path(path, write)
    try:
        with _directory(root, parts[:-1]) as directory:
            name = parts[-1]
            if write:
                try:
                    os.stat(name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    raise FileExistsError
                info = os.fstat(directory)
            else:
                info = _regular_stat(directory, name)
                # An ancestor workspace must not expose private sessions or authentication.
                home = Path.home()
                if info.st_nlink > 1:
                    raise ToolError("denied", "Hard-linked files are private.", terminal=True)
                private = [
                    home / ".local/state/yoke/sessions",
                    home / ".config/yoke/chatgpt",
                    home / ".config/yoke/keys",
                    home / ".local/state/yoke/memory",
                ]
                if name.casefold() in ("auth.json", "config.toml"):
                    private.extend(
                        [Path(os.getenv("CODEX_HOME", home / ".codex")), home / ".config/yoke"]
                    )
                for folder in private:
                    try:
                        if _identity(os.fstat(directory)) == _identity(folder.stat()):
                            raise ToolError(
                                "denied", "Session and credential files are private.", terminal=True
                            )
                    except FileNotFoundError:
                        continue
            yield directory, name, info
    except OSError as error:
        raise _workspace_error(error) from error
    except UnicodeEncodeError as error:
        raise ToolError("invalid_path", "The file path cannot be encoded by the filesystem.") from error


def _encode_text(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ToolError("invalid_text", "The file text must encode as UTF-8.") from error


@dataclass(frozen=True)
class _Skill:
    root: Path
    name: str
    description: str
    digest: str

    @property
    def source(self) -> Path:
        return self.root / self.name / "SKILL.md"


def _skill_bytes(directory: int) -> bytes:
    with _read_regular(directory, "SKILL.md", _regular_stat(directory, "SKILL.md")) as source:
        raw = source.read(_SKILL_LIMIT + 1)
    if len(raw) > _SKILL_LIMIT:
        raise ValueError(f"skill file exceeds {_SKILL_LIMIT} bytes")
    return raw


def _skill_parts(raw: bytes) -> tuple[bytes, bytes]:
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].rstrip(b"\r\n") != b"---":
        raise ValueError("missing YAML front matter")
    position = len(lines[0])
    for line in lines[1:]:
        if position > _HEADER_LIMIT:
            raise ValueError(f"YAML front matter exceeds {_HEADER_LIMIT} bytes")
        if line.rstrip(b"\r\n") == b"---":
            return raw[len(lines[0]) : position], raw[position + len(line) :]
        position += len(line)
    raise ValueError("missing closing YAML front matter delimiter")


def _skill_description(raw: bytes, name: str) -> str:
    header, body = _skill_parts(raw)
    try:
        attributes = yaml.safe_load(header.decode("utf-8"))
        body.decode("utf-8")
    except (UnicodeError, yaml.YAMLError, ValueError, RecursionError) as error:
        raise ValueError("invalid UTF-8 or YAML front matter") from error
    declared = attributes.get("name") if isinstance(attributes, dict) else None
    if not isinstance(declared, str) or declared.lower() != name:
        raise ValueError("skill name must match its directory")
    if len(name) > 64 or not _SKILL_NAME.fullmatch(name):
        raise ValueError("skill name must contain lowercase letters, digits and single hyphens")
    description = attributes.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ValueError("skill description must be a nonempty string of at most 1024 characters")
    return description.strip()


class SkillStore:
    @classmethod
    def from_config(cls, cfg, warn):
        roots = cfg.get("skill_roots", ["~/.config/yoke/skills"])
        store = cls([Path(p).expanduser() for p in roots], warn, cfg.get("_skill_filters"))
        if cfg.get("skill") and cfg["skill"] not in store.index():
            raise ValueError("Skill unavailable")
        return store

    def __init__(
        self, roots: list[Path], warn: Callable[[str], None], filters: dict[Path, set[str]] | None = None
    ):
        self.loaded: set[str] = set()
        self.has_body: Callable[[dict], bool] | None = None
        candidates: dict[str, list[_Skill]] = {}
        for root in dict.fromkeys(root.absolute() for root in roots):
            self._scan_root(root, candidates, warn, (filters or {}).get(root))
        self._skills: dict[str, _Skill] = {}
        for name, matches in sorted(candidates.items()):
            if len(matches) == 1:
                self._skills[name] = matches[0]
            else:
                sources = ", ".join(str(skill.source) for skill in matches)
                warn(f"Duplicate skill {name!r} disabled: {sources}")

    @staticmethod
    def _scan_root(
        root: Path,
        candidates: dict[str, list[_Skill]],
        warn: Callable[[str], None],
        allowed: set[str] | None,
    ) -> None:
        try:
            with _directory(root) as root_descriptor:
                for name in sorted(os.listdir(root_descriptor)):
                    if allowed is not None and name not in allowed:
                        continue
                    source = root / name / "SKILL.md"
                    try:
                        info = os.stat(name, dir_fd=root_descriptor, follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode):
                            raise ValueError("skill directory is a symbolic link")
                        if not stat.S_ISDIR(info.st_mode):
                            continue
                        descriptor = os.open(name, _DIRECTORY, dir_fd=root_descriptor)
                        try:
                            raw = _skill_bytes(descriptor)
                        finally:
                            os.close(descriptor)
                        description = _skill_description(raw, name)
                    except FileNotFoundError:
                        continue
                    except (OSError, ValueError) as error:
                        detail = error.strerror if isinstance(error, OSError) else str(error)
                        warn(f"Invalid skill {source}: {detail}")
                        continue
                    skill = _Skill(root, name, description, hashlib.sha256(raw).hexdigest())
                    candidates.setdefault(name, []).append(skill)
        except FileNotFoundError:
            return
        except OSError as error:
            warn(f"Cannot read skill root {root}: {error.strerror}")

    def index(self) -> dict[str, str]:
        return {name: skill.description for name, skill in self._skills.items()}

    def read(self, name: str) -> dict:
        """Verify the indexed version without marking it as visible."""
        skill = self._skills.get(name)
        if skill is None:
            raise ToolError("skill_unavailable", f"Skill {name!r} is unavailable.")
        try:
            with _directory(skill.root, (name,)) as directory:
                raw = _skill_bytes(directory)
        except (OSError, ValueError) as error:
            raise ToolError(
                "skill_changed", f"Indexed skill is no longer readable: {skill.source}"
            ) from error
        if hashlib.sha256(raw).hexdigest() != skill.digest:
            raise ToolError("skill_changed", f"Skill changed since indexing: {skill.source}")
        result = {"name": name, "source": str(skill.source), "sha256": skill.digest}
        _, raw_body = _skill_parts(raw)
        return {**result, "body": raw_body.decode("utf-8")}

    def load(self, name: str) -> dict:
        data = self.read(name)
        visible = self.has_body(data) if self.has_body is not None else name in self.loaded
        self.loaded.add(name)
        if visible:
            del data["body"]
            data["already_loaded"] = True
        return data


def local_tools(root: Path, skills: SkillStore, *, readback=False) -> list[Tool]:
    root = root.absolute()

    def prepare_read(path: str) -> str:
        with _workspace_target(root, path, write=False) as (_, _, info):
            return repr(_identity(info))

    async def read_file(path: str) -> dict:
        limit = 1024 * 1024 if readback else _TEXT_LIMIT
        with _workspace_target(root, path, write=False) as (directory, name, info):
            with _read_regular(directory, name, info) as source:
                raw = source.read(limit + 1)
        truncated = len(raw) > limit
        try:
            decoder = codecs.getincrementaldecoder("utf-8")()
            text = decoder.decode(raw[:limit], final=not truncated)
        except UnicodeDecodeError as error:
            raise ToolError("invalid_text", "The workspace file does not contain UTF-8 text.") from error
        if truncated:
            return {"text": text, "truncated": True, "original_bytes": max(info.st_size, len(raw))}
        return {"text": text}

    def prepare_write(path: str, text: str) -> str:
        digest = hashlib.sha256(_encode_text(text)).hexdigest()
        with _workspace_target(root, path, write=True) as (_, name, info):
            return repr((_identity(info), name, digest))

    async def write_file(path: str, text: str) -> dict:
        raw = _encode_text(text)
        digest = hashlib.sha256(raw).hexdigest()
        with _workspace_target(root, path, write=True) as (directory, name, _):
            descriptor = os.open(name, _EXCLUSIVE_WRITE, 0o600, dir_fd=directory)
            try:
                with os.fdopen(descriptor, "w+b") as target:
                    target.write(raw)
                    target.flush()
                    os.fsync(target.fileno())
                    target.seek(0)
                    observed = target.read(len(raw) + 1)
                    opened = os.fstat(target.fileno())
                    same_file = _identity(opened) == _identity(_regular_stat(directory, name))
                    if observed != raw or not same_file:
                        raise OSError("readback did not match the write")
            except OSError as error:
                raise ToolError(
                    "unknown_effect",
                    "The file may have been created, but readback could not verify it.",
                    terminal=True,
                ) from error
        return {"path": str(Path(path)), "sha256": digest, "bytes": len(raw), "verified": True}

    async def load_skill(name: str) -> dict:
        return skills.load(name)

    load_skill.store = skills
    return [
        Tool(
            "read_file",
            "Read UTF-8 text from the workspace.",
            schema(path=str),
            "read",
            read_file,
            prepare=prepare_read,
        ),
        Tool(
            "write_file",
            "Create and verify a new UTF-8 file under the workspace's out/ directory.",
            schema(path=str, text=str),
            "write",
            write_file,
            prepare=prepare_write,
        ),
        Tool(
            "load_skill",
            "Load the body of an indexed skill into this conversation.",
            schema(name=str),
            "read",
            load_skill,
            output_limit=256 * 1024,
        ),
    ]
