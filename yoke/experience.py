"""Manual candidates and versioned, evidence-checked automatic experience."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path

from . import memory_clock, memory_index, memory_queue, memory_sessions, memory_sources
from .memory_guard import Guard, branch_key, digest, file_source
from .memory_preferences import shared_facet
from .memory_rank import limit

_USAGE = "用法：propose 来源 内容 · confirm ID [有效天数] · list · forget ID · search 关键词"


def _terms(text):
    return memory_index.terms(text.casefold())


def _new_id(db):
    # The earliest manual stores used plain INTEGER PRIMARY KEY. Keep their high
    # water mark even when the highest row has been forgotten. Fresh stores use NULL.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_id'").fetchone():
        return None
    return db.execute("UPDATE legacy_id SET last=last+1 RETURNING last").fetchone()[0]


def _item(row):
    return {key: row[key] for key in ("id", "source", "content")}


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
    def __init__(self, workspace, guard=None, *, personal=False):
        self.root = Path(workspace).resolve()
        self.guard = guard or Guard()
        self.personal = personal
        self.route = ""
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
                schema = db.execute("SELECT sql FROM sqlite_master WHERE name='experience'").fetchone()[
                    0
                ]
                if "AUTOINCREMENT" not in schema.upper():
                    db.execute("CREATE TABLE IF NOT EXISTS legacy_id (last INTEGER NOT NULL)")
                    db.execute(
                        "INSERT INTO legacy_id SELECT 0 WHERE NOT EXISTS(SELECT 1 FROM legacy_id)"
                    )
                    db.execute(
                        "UPDATE legacy_id SET last=max(last,coalesce((SELECT max(id) FROM experience),0))"
                    )
                columns = {r[1] for r in db.execute("PRAGMA table_info(experience)")}
                for column, kind in (
                    ("bindings", "TEXT"),
                    ("branch", "TEXT"),
                    ("facet", "TEXT"),
                    ("useful", "INTEGER DEFAULT 0"),
                    ("wrong", "INTEGER DEFAULT 0"),
                    ("version", "INTEGER"),
                    ("route", "TEXT"),
                    ("indexed", "INTEGER NOT NULL DEFAULT 0"),
                    ("delivered", "INTEGER NOT NULL DEFAULT 0"),
                    ("last_used", "REAL"),
                ):
                    if column not in columns:
                        db.execute(f"ALTER TABLE experience ADD COLUMN {column} {kind}")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS experience_clock("
                    "topic TEXT PRIMARY KEY, version INTEGER NOT NULL)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS experience_route ON experience(route,branch,facet)"
                )
                memory_sources.setup(db)
            yield db

    def _find(self, query, active=False, preferred=()):
        return [row for _, _, _, row in self._matches(query, active, preferred)]

    def _matches(self, query, active, preferred):
        query = memory_index.normalize(query)
        words = memory_index.terms(query)
        matches = []
        with self._open() as db:
            # The first write can roll back both the data and schema, leaving an empty file.
            if (
                db is None
                or not db.execute("SELECT 1 FROM sqlite_master WHERE name='experience'").fetchone()
            ):
                return []
            sql = "SELECT * FROM experience WHERE 1"
            params = []
            if active:
                sql += " AND expires > ?"
                params.append(time.time())
            ids, args = memory_index.candidates(db, query, words, preferred)
            if ids:
                sql += " AND " + ids
                params.extend(args)
            for row in db.execute(sql, params):
                if "version" in row.keys() and row["version"] and row["route"] != self.route:
                    continue
                text = memory_index.normalize(row["source"] + " " + row["content"])
                literals = memory_index.terms(text)
                score = len(words & literals)
                if not score and "version" in row.keys() and row["version"]:
                    # Try token prefixes for cold identifiers embedded in longer questions.
                    starts = memory_index.prefixes(words)
                    if starts and any(token.startswith(starts) for token in literals):
                        score = 0.5
                if query and query in text:
                    score += len(words) + 1
                if row["id"] in preferred:
                    score += 2 * len(words) + 2
                if not query or score:
                    used = row["delivered"] if "version" in row.keys() and row["version"] else 0
                    matches.append((score, used, row["id"], row))
        return sorted(matches, reverse=True)

    def _bindings(self, source, content, verified):
        self.guard.require_safe(source + " " + content)
        item = dict(id=2**63, source=source, content=content)
        if len(json.dumps([item], ensure_ascii=False).encode()) > 2048:
            raise ValueError("候选超出 2048 字节，请精简内容")
        files = {}
        if verified is not None:
            files = verified
            if not files or any(digest(self.root, k) != v for k, v in files.items()):
                raise ValueError("验证后来源已变化，请重新验证")
        elif (name := file_source(source, self.root)) is not None:
            files[name] = digest(self.root, name)
        return json.dumps(files, sort_keys=True)

    def _existing(self, db, branch, facet):
        return db.execute(
            "SELECT * FROM experience WHERE route=? AND branch IS ? AND facet=?",
            (self.route, branch, facet),
        ).fetchone()

    def retire(self, facet, *, branch, version, db, quote=None, source=None, files=None):
        """Invalidate older versions before a correction has finished processing."""
        if not db.in_transaction:
            raise ValueError("自动经验需要写入事务")
        if branch is not None and branch != branch_key(self.root):
            return False
        # Reserve the next version for this correction's own completion.
        memory_queue.advance(db, self.route, branch, facet, version - 1)
        old = self._existing(db, branch, facet)
        if not old or old["version"] >= version:
            return False
        # Repeating an existing correction is not another replacement. A new
        # background vote may append a source, but need not disable this one.
        if (old["content"], old["source"], old["bindings"]) == (
            quote,
            source,
            json.dumps(files, sort_keys=True),
        ) and not self.issue(old):
            return False
        memory_index.remove(db, old)
        memory_sources.retire(db, old, memory_clock.topic(self.route, branch, facet))
        db.execute("DELETE FROM experience WHERE id=?", (old["id"],))
        return True

    def learn(self, facet, content, *, source, branch, verified=None, version, db=None, origin="direct"):
        """Apply a validated observation. Replaying a job cannot renew its TTL."""
        if db is None:
            with self._open(create=True) as connection:
                return self.learn(
                    facet,
                    content,
                    source=source,
                    branch=branch,
                    verified=verified,
                    version=version,
                    db=connection,
                    origin=origin,
                )
        if not db.in_transaction:
            raise ValueError("自动经验需要写入事务")
        if branch is not None and branch != branch_key(self.root):
            return None
        if not all(isinstance(v, str) and v.strip() and "\0" not in v for v in (facet, content, source)):
            raise ValueError("经验字段无效")
        if type(version) is not int or not 0 < version < 2**63:
            raise ValueError("经验版本无效")
        self.guard.require_safe(facet)
        bindings = self._bindings(source, content, verified)
        if not memory_queue.advance(db, self.route, branch, facet, version):
            return None
        topic = memory_clock.topic(self.route, branch, facet)
        now = time.time()
        # Automatic observations cannot promote, displace or bypass manual records.
        manual = db.execute(
            "SELECT 1 FROM experience WHERE version IS NULL AND facet=? "
            "AND (branch IS NULL OR branch=?) AND (expires IS NULL OR expires>?)",
            (facet, branch, now),
        ).fetchone()
        if manual:
            return None
        old = self._existing(db, branch, facet)
        if source == "已验证修复":
            origin = "verified"
        if old:
            if (old["content"], old["bindings"], old["source"]) == (content, bindings, source):
                if old["expires"] and old["expires"] > now:
                    memory_sources.reaffirm(db, old, version, origin)
                    return old["id"]
            # Retire the ID and remove searchable copies atomically with replacement.
            memory_index.remove(db, old)
        ident = db.execute(
            "INSERT INTO experience(id,source,content,expires,bindings,branch,facet,version,route) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                _new_id(db),
                source,
                content,
                now + memory_sources.LIFETIME,
                bindings,
                branch,
                facet,
                version,
                self.route,
            ),
        ).lastrowid
        if old:
            memory_sources.retire(db, old, topic)
            db.execute("DELETE FROM experience WHERE id=?", (old["id"],))
        memory_sources.successor(db, topic, ident)
        memory_sources.add(db, ident, version, origin, now + memory_sources.LIFETIME)
        memory_index.add(db, ident, source, content)
        return ident

    def _current(self, branch, *, only=(), facets=False):
        if branch is not None and branch != branch_key(self.root):
            return []
        with self._open() as db:
            if (
                db is None
                or not db.execute("SELECT 1 FROM sqlite_master WHERE name='experience_clock'").fetchone()
            ):
                return []
            sql = (
                "SELECT * FROM experience WHERE route=? AND branch IS ? "
                "AND version IS NOT NULL AND expires>?"
            )
            if only:
                sql += " AND facet IN (" + ",".join("?" for _ in only) + ")"
            rows = db.execute(sql + " ORDER BY version DESC", (self.route, branch, time.time(), *only))
            result = []
            for row in rows:
                if not self.issue(row):
                    item = _item(row)
                    if not only or facets:
                        item["facet"] = row["facet"]
                    result.append(item)
                    if not only and len(result) == 8:
                        break
            return result

    def recent(self, branch, *, only=()):
        return self._current(branch, only=only, facets=True)

    def manual_facets(self, branch):
        with self._open() as db:
            if not db or "facet" not in {r[1] for r in db.execute("PRAGMA table_info(experience)")}:
                return set()
            return {
                row["facet"]
                for row in db.execute(
                    "SELECT * FROM experience WHERE facet IS NOT NULL AND (expires IS NULL OR expires>?)",
                    (time.time(),),
                )
                if not row["branch"] or row["branch"] == branch
            }

    def preferences(self, branch, *, facets=False):
        return self._current(branch, only=("language", "format", "detail"), facets=facets)

    def context_candidates(self, branch, topics):
        # Include explicitly requested subjects even when the query and the original
        # quote have no common tokens (for example English vs Chinese).
        return self._current(branch, only=("language", "format", "detail", *topics), facets=True)

    def delivered(self, ids):
        if not ids:
            return
        with self._open(create=True) as db:
            db.executemany(
                "UPDATE experience SET delivered=delivered+1,last_used=? WHERE id=? "
                "AND (version IS NULL OR route=?)",
                [(time.time(), ident, self.route) for ident in set(ids)],
            )

    def issue(self, row, tree=None):
        if self.guard.sensitive(row["source"] + " " + row["content"]):
            return "疑似凭据"
        # Both scored matches and implicit preferences pass here. Keep rejected
        # rows addressable for inspection and deletion without exposing the quote.
        if self.personal:
            data = dict(row)
            if not (
                data.get("version")
                and data.get("branch") is None
                and row["source"] == "个人偏好"
                and data.get("facet")
                and shared_facet(row["content"]) == data["facet"]
            ):
                return "无法确认跨项目偏好"
        if "version" in row.keys() and row["version"]:
            if row["route"] != self.route:
                return "服务已变化"
            if row["wrong"]:
                return "纠错后已停用"
            if not row["expires"] or row["expires"] <= time.time():
                return "自动经验已过期"
        if "branch" in row.keys() and row["branch"] and row["branch"] != branch_key(self.root):
            return "来源分支已变化"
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

    def scored(self, query, tree=None, *, preferred=()):
        """Unbudgeted valid candidates. The caller ranks across stores before truncating."""
        if not isinstance(query, str) or not query.strip():
            return []
        return [
            (score, used, dict(_item(row), facet=row["facet"] if "facet" in row.keys() else None))
            for score, used, _, row in self._matches(query.strip(), True, preferred)
            if not self.issue(row, tree)
        ]

    def confirmed(self, facets, tree=None):
        """Include manual overrides even if only the competing record matched."""
        if not facets:
            return []
        with self._open() as db:
            if not db or "facet" not in {r[1] for r in db.execute("PRAGMA table_info(experience)")}:
                return []
            rows = db.execute(
                "SELECT * FROM experience WHERE facet IS NOT NULL AND expires>?", (time.time(),)
            )
            return [
                (0, 0, dict(_item(row), facet=row["facet"]))
                for row in rows
                if row["facet"] in facets and not self.issue(row, tree)
            ]

    def recall(self, query, tree=None, *, preferred=()):
        """Single-store compatibility entry point."""
        return limit(_item(item) for _, _, item in self.scored(query, tree, preferred=preferred))

    def feedback(self, ident, result, recalled):
        if not re.fullmatch(r"[1-9][0-9]{0,18}", ident) or int(ident) not in recalled:
            raise ValueError("只能评价本轮实际召回的经验 ID")
        with self._open(create=True) as db:
            return self.rate(db, int(ident), result)

    def rate(self, db, ident, result):
        if result not in ("useful", "wrong"):
            raise ValueError("/memory feedback ID useful|wrong")
        row = db.execute("SELECT * FROM experience WHERE id=?", (ident,)).fetchone()
        if not row or not row["expires"] or row["expires"] <= time.time() or self.issue(row):
            raise ValueError("经验已失效")
        if result == "wrong":
            db.execute("UPDATE experience SET wrong=wrong+1, expires=NULL WHERE id=?", (ident,))
            if row["version"]:
                memory_queue.advance(db, self.route, row["branch"], row["facet"], time.time_ns())
                memory_index.remove(db, row)
                db.execute("UPDATE experience SET indexed=0 WHERE id=?", (ident,))
                return f"#{ident} 已标记错误，暂停召回"
            return f"#{ident} 已标记错误，暂停召回，需重新确认"
        db.execute("UPDATE experience SET useful=useful+1 WHERE id=?", (ident,))
        return f"#{ident} 已标记有效"

    def lookup(self, db, ident, branch):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='experience'").fetchone():
            return None
        row = db.execute("SELECT * FROM experience WHERE id=?", (ident,)).fetchone()
        if row:
            data = dict(row)
            if data.get("version") and data["route"] != self.route:
                return None
            if data.get("branch") and data["branch"] != branch:
                return None
        return row

    def forget(self, db, row):
        if row["version"]:
            memory_queue.advance(db, self.route, row["branch"], row["facet"], time.time_ns())
            memory_sessions.forget(db, self.route, row["branch"], row["facet"])
            memory_index.remove(db, row)
        memory_sources.forget(db, row["id"])
        db.execute("DELETE FROM experience WHERE id=?", (row["id"],))

    def change(self, args, *, verified=None, facet=None, prefix=""):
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
                    lines.append(f"#{prefix}{row['id']} {reason} · 已隔离")
                    continue
                expires = row["expires"]
                status = "候选" if expires is None else ("已确认" if expires > now else "已过期")
                if "version" in row.keys() and row["version"]:
                    scope = "项目" if row["branch"] is not None else "全局"
                    status = f"自动生效 · {scope} · {row['facet']} · 已送达 {row['delivered']}"
                if "useful" in row.keys() and (row["useful"] or row["wrong"]):
                    status += f" · 有效 {row['useful']} · 纠错 {row['wrong']}"
                lines.append(f"#{prefix}{row['id']} {status} 来源：{row['source']} · {row['content']}")
            return "\n".join(lines) or "暂无相关经验"
        if cmd == "propose" and len(parts) >= 2:
            source, content = parts[0], " ".join(parts[1:])
            bindings = self._bindings(source, content, verified)
            branch = None if facet else branch_key(self.root)
            with self._open(create=True) as db:
                existing = db.execute(
                    "SELECT id FROM experience WHERE source=? AND content=? AND bindings=? "
                    "AND branch IS ? AND facet IS ? AND version IS NULL AND (expires IS NULL OR expires>?)",
                    (source, content, bindings, branch, facet, time.time()),
                ).fetchone()
                if existing:
                    return f"已有相同记录 #{existing['id']}"
                ident = db.execute(
                    "INSERT INTO experience(id, source, content, bindings, branch, facet) VALUES (?, ?, ?, ?, ?, ?)",
                    (_new_id(db), source, content, bindings, branch, facet),
                ).lastrowid
                memory_sources.add(db, ident, time.time_ns(), "verified" if verified else "manual")
            return f"已提交候选 #{ident} 来源：{source}"
        if not ((cmd == "confirm" and len(parts) in (1, 2)) or (cmd == "forget" and len(parts) == 1)):
            raise ValueError(_USAGE)
        if any(not re.fullmatch(r"[1-9][0-9]{0,18}", p) or int(p) >= 2**63 for p in parts):
            raise ValueError("ID 和有效天数必须为正整数")
        ident = int(parts[0])
        with self._open(create=True) as db:
            row = db.execute("SELECT * FROM experience WHERE id=?", (ident,)).fetchone()
            if row is None or (row["version"] and row["route"] != self.route):
                raise ValueError("经验不存在")
            label = f"#{ident} 来源：{row['source']}"
            if cmd == "forget":
                self.forget(db, row)
                return f"已忘记 #{ident}"
            if reason := self.issue(row):
                raise ValueError(reason + "，请核对后重新提交候选")
            if row["version"]:
                raise ValueError("自动经验由来源校验生效，无需确认")
            if row["facet"]:
                other = db.execute(
                    "SELECT id FROM experience WHERE facet=? AND id!=? AND expires>? "
                    "AND (version IS NULL OR route=?)",
                    (row["facet"], ident, time.time(), self.route),
                ).fetchone()
                if other:
                    raise ValueError(f"与已确认偏好 #{other['id']} 可能冲突，请先核对并 forget 旧 ID")
            days = int(parts[1]) if len(parts) == 2 else 30
            if days > 3650:
                raise ValueError("有效天数应在 1–3650 之间")
            db.execute("UPDATE experience SET expires=? WHERE id=?", (time.time() + days * 86400, ident))
            return f"已确认 {label}，有效期 {days} 天"
