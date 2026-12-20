"""Manual, workspace-local experience candidates and time-limited recall."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

from .memory_guard import Guard, digest, file_source

_USAGE = "用法：propose 来源 内容 · confirm ID [有效天数] · list · forget ID · search 关键词"


def _terms(text):
    terms = set()
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.casefold()):
        if word.isascii() or len(word) == 1:
            terms.add(word)
        else:
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
    return terms


def _check(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    valid = (
        stat.S_ISDIR(info.st_mode) if directory else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("经验库必须私有且不能使用链接")
    return True


class Experience:
    def __init__(self, workspace, guard=None):
        self.root = Path(workspace).resolve()
        self.guard = guard or Guard()
        key = hashlib.sha256(os.fsencode(Path(workspace).resolve())).hexdigest()
        self.path = Path.home() / ".local/state/yoke/memory" / (key + ".sqlite3")

    @contextmanager
    def _open(self, create=False):
        root = self.path.parent
        if any(p.is_symlink() for p in root.parents[:3]):
            raise ValueError("经验库目录不能使用链接")
        if not _check(root, directory=True):
            if not create:
                yield None
                return
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check(root, directory=True)
        for suffix in ("-journal", "-wal", "-shm"):
            _check(self.path.with_name(self.path.name + suffix))
        if not _check(self.path):
            if not create:
                yield None
                return
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            if create:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS experience (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
                    content TEXT NOT NULL, expires REAL, bindings TEXT)""")
                if "bindings" not in {r[1] for r in db.execute("PRAGMA table_info(experience)")}:
                    db.execute("ALTER TABLE experience ADD COLUMN bindings TEXT")
            yield db

    def _find(self, query, active=False):
        query = unicodedata.normalize("NFKC", query)
        terms = _terms(query)
        sql = "SELECT * FROM experience"
        params = ()
        if active:
            sql += " WHERE expires > ?"
            params = (time.time(),)
        matches = []
        with self._open() as db:
            if db is None:
                return []
            for row in db.execute(sql, params):
                text = unicodedata.normalize("NFKC", row["source"] + " " + row["content"]).casefold()
                score = len(terms & _terms(text))
                if query and query.casefold() in text:
                    score += len(terms) + 1
                if not query or score:
                    matches.append((score, row["id"], row))
        return [row for _, _, row in sorted(matches, reverse=True)]

    def issue(self, row, tree=None):
        if self.guard.sensitive(row["source"] + " " + row["content"]):
            return "疑似凭据"
        raw = row["bindings"] if "bindings" in row.keys() else None
        if raw is None:
            if file_source(row["source"], self.root) is not None or re.fullmatch(
                "[0-9a-f]{12}", row["source"]
            ):
                return "旧来源未核验"
            return None
        try:
            files = json.loads(raw)
            source = file_source(row["source"], self.root)
            if not isinstance(files, dict) or (source is not None and source not in files):
                return "来源未核验"
            for name, expected in files.items():
                if digest(self.root, name) != expected or (tree and digest(tree, name) != expected):
                    return "来源已变化"
        except ValueError:
            return "来源不可核验"
        return None

    def audit(self):
        return [f"#{row['id']} {reason}" for row in self._find("") if (reason := self.issue(row))]

    def recall(self, query, tree=None):
        if not isinstance(query, str) or not query.strip():
            return []
        result = []
        for row in self._find(query.strip(), active=True):
            if self.issue(row, tree):
                continue
            item = {key: row[key] for key in ("id", "source", "content")}
            if len(json.dumps(result + [item], ensure_ascii=False).encode()) <= 2048:
                result.append(item)
                if len(result) == 3:
                    break
        return result

    def change(self, args, *, verified=None):
        if (
            not isinstance(args, list)
            or not args
            or any(not isinstance(arg, str) or not arg.strip() or "\0" in arg for arg in args)
        ):
            raise ValueError(_USAGE)
        cmd, *parts = [arg.strip() for arg in args]
        self.guard.require_safe(" ".join(parts))
        if (cmd == "list" and not parts) or (cmd == "search" and parts):
            lines = []
            now = time.time()
            for row in self._find(" ".join(parts)):
                if reason := self.issue(row):
                    lines.append(f"#{row['id']} {reason} · 已隔离")
                    continue
                expires = row["expires"]
                status = "候选" if expires is None else ("已确认" if expires > now else "已过期")
                lines.append(f"#{row['id']} {status} 来源：{row['source']} · {row['content']}")
            return "\n".join(lines) or "暂无相关经验"
        if cmd == "propose" and len(parts) >= 2:
            source, content = parts[0], " ".join(parts[1:])
            if (
                len(
                    json.dumps(
                        [dict(id=2**63, source=source, content=content)], ensure_ascii=False
                    ).encode()
                )
                > 2048
            ):
                raise ValueError("候选超出 2048 字节，请精简内容")
            files = {}
            if verified is not None:
                files = verified
                if not files or any(digest(self.root, k) != v for k, v in files.items()):
                    raise ValueError("验证后来源已变化，请重新验证")
            elif (name := file_source(source, self.root)) is not None:
                files[name] = digest(self.root, name)
            with self._open(create=True) as db:
                ident = db.execute(
                    "INSERT INTO experience(source, content, bindings) VALUES (?, ?, ?)",
                    (source, content, json.dumps(files)),
                ).lastrowid
            return f"已提交候选 #{ident} 来源：{source}"
        if not ((cmd == "confirm" and len(parts) in (1, 2)) or (cmd == "forget" and len(parts) == 1)):
            raise ValueError(_USAGE)
        if any(not re.fullmatch(r"[1-9][0-9]{0,18}", p) or int(p) >= 2**63 for p in parts):
            raise ValueError("ID 和有效天数必须为正整数")
        ident = int(parts[0])
        with self._open() as db:
            if db is None:
                raise ValueError("经验不存在")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM experience WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise ValueError("经验不存在")
            label = f"#{ident} 来源：{row['source']}"
            if cmd == "forget":
                db.execute("DELETE FROM experience WHERE id=?", (ident,))
                return f"已忘记 #{ident}"
            if reason := self.issue(row):
                raise ValueError(reason + "，请核对后重新提交候选")
            days = int(parts[1]) if len(parts) == 2 else 30
            if days > 3650:
                raise ValueError("有效天数应在 1–3650 之间")
            db.execute("UPDATE experience SET expires=? WHERE id=?", (time.time() + days * 86400, ident))
            return f"已确认 {label}，有效期 {days} 天"
