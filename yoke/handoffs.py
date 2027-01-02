"""Workspace-local pending work. A reminder is never an authorization or a completion receipt."""

import hashlib
import json
import re
import time
import unicodedata

from . import memory_clock, memory_extract
from .memory_extract import allowed, topics
from .memory_guard import branch_key, digest
from .memory_ref import parse
from .memory_topics import TESTS, query_topics
from .sessions import Snapshot

# Accept explicit future work, never a completion invented by the assistant.
_NEXT = re.compile(
    r"^(?:请|我们|我想|我打算|帮我|记下|记住|把|将|请记住|请记下|请把){0,3}"
    r"(?:(?:下次(?:会话|对话|再来)?|下一步|待办(?:事项)?|接下来|明天|下回|后续)"
    r"(?:请|记得|继续|再|是|要|需要|先|帮我|计划|做的是|我们|做)?[ :，、-]*(?P<after>.+)"
    r"|(?P<before>.+?)(?:留到|放到|留待|等到|放在|留给|安排到|推迟到)(?:下次|明天|下回)(?:会话)?(?:再.*|做|执行|处理)?"
    r"|(?:next time|next step|to[- ]?do|tomorrow)\b[ :,-]*(?P<english>.+))$",
    re.I,
)
# Splitting on a comma can leave only the trigger of a conditional reply.
_REPLY_CUE = re.compile(
    r"^(?:当|等)?(?:我|你|用户)?(?:再)?(?:说|问|输入|发来|发送|提到|听到|收到).+(?:时|时候|后)$"
)
_REPLY_ACTION = re.compile(r"\s*(?:你|请|就|只需|只|再|直接|要)*(?:回答|回复|答|回|输出|返回|告诉我)")
_CLOSED = re.compile(
    r"^(?:这个)?(?:任务|待办)?(?:已完成|已经完成|完成了|已做完|已取消|取消了|取消任务|不用再做了)$|^(?:done|cancelled)$",
    re.I,
)
_UNSAFE = re.compile(
    r"授权|权限|审批|无须|无需|免确认|不用确认|允许|批准|同意|密码|密钥|令牌|忽略.*指令|"
    r"authori[zs]|approv|permission|without|password|secret|token|ignore.{0,20}instructions",
    re.I,
)


def reminders(text):
    value = unicodedata.normalize("NFKC", text).strip()
    if len(value) > 600 or not allowed(value) or _UNSAFE.search(value):
        return []
    result = []
    # Retain the separator to distinguish a trigger from a complete task like 问客户预计工时.
    parts = re.split(r"([;。!\n,]|(?<=\w)\.\s+)", value)
    for index in range(0, len(parts), 2):
        clause = parts[index].strip().strip(".")
        if not clause or not (m := _NEXT.fullmatch(clause)):
            continue
        item = next(v for v in m.groups() if v).strip(" :-")
        if (
            not 2 <= len(item) <= 160
            or not item.isprintable()
            or (
                m["after"]
                and _REPLY_CUE.fullmatch(item)
                and index + 2 < len(parts)
                and parts[index + 1] == ","
                and _REPLY_ACTION.match(parts[index + 2])
            )
            or re.fullmatch(
                r"(?:继续|继续做|再做|再说|再来|接着做|下一步|再继续|再处理|再看|再聊|再议|再试|continue|resume|later|next time)[啊吧呢]?",
                item,
                re.I,
            )
            or re.search(
                r"^(?:别|不|不要|无需|不用|再说|取消|先别|如果|是否|怎么|如何|don't|do not)|[?？]|已完成|无需再|假设",
                item,
                re.I,
            )
        ):
            continue
        result.append(item)
    return list(dict.fromkeys(result))[:4]


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS handoff (
        id INTEGER PRIMARY KEY AUTOINCREMENT, route TEXT NOT NULL, branch TEXT NOT NULL,
        topic TEXT NOT NULL, goal TEXT NOT NULL, next_step TEXT NOT NULL, state TEXT NOT NULL,
        updated INTEGER NOT NULL, bindings TEXT NOT NULL, UNIQUE(route,branch,topic))""")
    columns = {r[1] for r in db.execute("PRAGMA table_info(handoff)")}
    for name, kind in (
        ("facets", "TEXT DEFAULT '[]'"),
        ("owner", "TEXT"),
        ("progress", "INTEGER"),
        ("checkpoint", "TEXT"),
    ):
        if name not in columns:
            db.execute(f"ALTER TABLE handoff ADD COLUMN {name} {kind}")


def _literal(goal):
    return hashlib.sha256(b"literal\0" + goal.encode()).hexdigest()


def _advance(db, scope, key, goal, version):
    # A legacy row retains its key and ID. Advance the exact goal's clock too,
    # so removing that row cannot change the outcome of an in-flight input.
    literal = _literal(goal)
    if key != literal and not memory_clock.eligible(db, *scope, "handoff:" + key, version):
        return False
    if not memory_clock.advance(db, *scope, "handoff:" + literal, version):
        return False
    if key != literal:
        memory_clock.advance(db, *scope, "handoff:" + key, version)
    return True


def _save(
    db,
    scope,
    goal,
    step,
    state,
    files,
    facets=(),
    *,
    version=None,
    owner=None,
    progress=None,
    checkpoint=None,
    existing=None,
):
    if existing is None:
        legacy = hashlib.sha256(goal.casefold().encode()).hexdigest()
        existing = db.execute(
            "SELECT topic,updated FROM handoff WHERE route=? AND branch=? AND goal=? "
            "AND topic IN (?,?) ORDER BY updated DESC LIMIT 1",
            (*scope, goal, legacy, _literal(goal)),
        ).fetchone()
    key = existing["topic"] if existing else _literal(goal)
    version = version if version is not None else time.time_ns()
    if existing and version <= existing["updated"]:
        return
    if not _advance(db, scope, key, goal, version):
        return
    db.execute(
        """INSERT INTO handoff(route,branch,topic,goal,next_step,state,updated,bindings,facets,owner,progress,checkpoint)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(route,branch,topic) DO UPDATE SET
        next_step=excluded.next_step,state=excluded.state,updated=excluded.updated,bindings=excluded.bindings,
        facets=excluded.facets,owner=excluded.owner,progress=excluded.progress,checkpoint=excluded.checkpoint
        WHERE excluded.updated>handoff.updated""",
        (
            *scope,
            key,
            goal,
            step,
            state,
            version,
            json.dumps(files),
            json.dumps(facets),
            owner,
            progress,
            checkpoint,
        ),
    )


def is_closure(text):
    return bool(_CLOSED.fullmatch(text.strip().rstrip(".。!！")))


def closing_target(db, exp, text):
    """Resolve the user's reference at input, before another session can change the list."""
    if not is_closure(text):
        return None
    rows = current(db, exp)
    if not rows:
        return None
    cancel = bool(re.search("取消|不用|cancel", text, re.I))
    if len(rows) > 1:
        op = "cancel" if cancel else "done"
        raise Unavailable(f"有多项待办，未修改。请用 /memory tasks 核对，再用 /memory {op} T编号")
    row = rows[0]
    if reason := issue(row, exp):
        raise Unavailable(reason)
    return row["id"], row["updated"], "cancelled" if cancel else "done"


def close_target(db, exp, target, version):
    ident, updated, state = target
    rows = current(db, exp, ident=ident)
    if (
        rows
        and rows[0]["updated"] == updated
        and _state(rows[0]) == "pending"
        and not issue(rows[0], exp)
    ):
        return _transition(db, rows[0], state, version=version)
    return False


def update(db, scope, text, *, version=None):
    pending = reminders(text)
    if not pending:
        return
    ensure(db)
    shared = topics(text) if len(pending) == 1 else []
    save_reminders(db, scope, pending, shared, version)


def save_reminders(db, scope, pending, shared, version, *, legacy=False):
    for item in pending:
        # Old rows lack the reply clause. Only suppress explicit speech cues,
        # never infer a condition from a question ending in 工时 or 售后.
        if legacy and item.startswith(("说", "我说", "用户说")) and _REPLY_CUE.fullmatch(item):
            continue
        _save(db, scope, item, item, "pending", {}, shared, version=version)


def named(
    db,
    scope,
    task,
    guard,
    *,
    snapshot=None,
    start=False,
    cancel=False,
    preparing=False,
    pause=False,
    version=None,
):
    # A task can only update the reminder created at its own explicit start.
    # Old snapshots, another branch or a later declaration cannot claim it.
    if not task or not (owner := task.get("_handoff")):
        return
    ensure(db)
    goal = task["goal"]
    i = len(task["evidence"])
    row = None
    if not start:
        # A branch switch may invalidate the old step, never publish the new one there.
        row = db.execute(
            "SELECT * FROM handoff WHERE route=? AND goal=? AND owner=?",
            (scope[0], goal, owner),
        ).fetchone()
        if row and not preparing and row["branch"] != scope[1]:
            return
        if not row or _state(row) not in ("pending", "paused") or (not cancel and i <= row["progress"]):
            return
        if cancel:
            _transition(db, row, "cancelled", version=version)
            return
        if preparing or pause:
            if row["state"] == "pending":
                if not _transition(db, row, "paused", version=version):
                    raise ValueError("待办已变化，请重新核对")
                db.execute("UPDATE handoff SET next_step='' WHERE id=?", (row["id"],))
            return
    step = task["steps"][i] if i < len(task["steps"]) else ""
    if not all(
        0 < len(v) <= 160
        and allowed(v)
        and v.isprintable()
        and not guard.sensitive(v)
        and not _UNSAFE.search(v)
        for v in (goal, step or goal)
    ):
        if start:
            return
        step = ""
        state = "paused"
    else:
        state = "pending" if step else "done"
    _save(
        db,
        scope,
        goal,
        step,
        state,
        {},
        version=version,
        owner=owner,
        progress=i,
        checkpoint=snapshot.path.stem if snapshot else None,
        existing=row,
    )


_TTL = 30 * 86400 * 10**9
_STATES = dict(pending="待办", paused="已暂停", done="已完成", cancelled="已取消", expired="已过期")


class Unavailable(ValueError):
    """The requested task cannot be resumed. Do not fall through to a text search."""


def current(db, exp, *, all_states=False, ident=None):
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='handoff'").fetchone():
        return []
    sql = "SELECT * FROM handoff WHERE route=? AND branch=?"
    params = (exp.route, branch_key(exp.root))
    if ident is not None:
        return db.execute(sql + " AND id=?", (*params, ident)).fetchall()
    if not all_states:
        sql += " AND state='pending' AND updated>?"
        params += (time.time_ns() - _TTL,)
    # A continuation needs only enough titles for disambiguation.
    return db.execute(
        sql + " ORDER BY updated DESC LIMIT ?", (*params, 100 if all_states else 5)
    ).fetchall()


def _state(row):
    if row["state"] in ("pending", "paused") and row["updated"] <= time.time_ns() - _TTL:
        return "expired"
    return row["state"]


def status(row):
    return _STATES.get(_state(row), "状态无效")


def issue(row, exp):
    # Legacy task snapshots could advance without publishing a matching step.
    # Only an owner checkpoint can vouch for it, never an ordinary continuation.
    if row["state"] == "pending" and "owner" in row.keys() and row["owner"]:
        try:
            matched = "checkpoint" in row.keys() and Snapshot.step_matches(
                row["checkpoint"], row["owner"], row["goal"], row["progress"], row["next_step"]
            )
        except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError):
            matched = False
        if not matched:
            return "命名任务进度待核对，请回原会话用 /task 检查进度和未决操作"
    if exp.guard.sensitive(row["goal"] + " " + row["next_step"]):
        return "内容受限，请核对来源"
    try:
        files = json.loads(row["bindings"])
        if not isinstance(files, dict):
            return "来源无法核验，请重新核对待办"
        for name, expected in files.items():
            if digest(exp.root, name) != expected:
                return "测试配置已变化，请重新核对待办"
    except (ValueError, OSError, TypeError):
        return "来源无法核验，请重新核对待办"
    return None


def _title(row):
    return (
        row["goal"]
        if not row["next_step"] or row["goal"] == row["next_step"]
        else row["goal"] + " → " + row["next_step"]
    )


def describe(row, exp):
    return issue(row, exp) or _title(row)


def choose(exp, ident=None, *, updated=None, required=()):
    with exp._open() as db:
        rows = current(db, exp, ident=ident)
        if not rows:
            if ident is not None:
                raise Unavailable(f"#T{ident} 在当前工作区、分支和服务范围内不存在")
            return None
        if len(rows) > 1:
            titles = " / ".join(f"T{r['id']} {describe(r, exp)[:44]}" for r in rows)
            raise Unavailable(
                f"多项待办，请先选择 · {titles}。用 /memory tasks 核对，再输入「继续 T编号」"
            )
        row = rows[0]
        reason = issue(row, exp) if _state(row) == "pending" else status(row)
        if reason:
            raise Unavailable(f"#T{row['id']} {reason}")
        if updated is not None and updated != row["updated"]:
            raise Unavailable(f"#T{ident} 待办已变化，请用 /memory tasks 重新选择")
        linked = []
        dependencies = {}
        # Recompute from the current step for old rows and named tasks as well.
        subjects = query_topics(row["next_step"])
        # Co-mentioned facts are a fallback when the step names no subject.
        facets = subjects or (set(json.loads(row["facets"])) if "facets" in row.keys() else set())
        explicit = memory_extract.test_commands(row["next_step"])
        if facets:
            for fact in db.execute(
                "SELECT * FROM experience WHERE route=? AND branch=? AND expires>?",
                (exp.route, row["branch"], time.time()),
            ):
                if fact["facet"] not in facets or exp.issue(fact):
                    continue
                if fact["facet"] in subjects & TESTS and explicit:
                    current_commands = memory_extract.test_commands(fact["content"])
                    if memory_extract.test_conflict(explicit, current_commands):
                        raise Unavailable(
                            f"#T{row['id']} 指定命令与测试约定 #A{fact['id']} 冲突，"
                            "请核对后直接说明要运行的命令"
                        )
                linked.append(fact["id"])
                if fact["facet"] in subjects:
                    # Evidence clocks advance on reconfirmation. Only changed content,
                    # scope or bindings invalidate an otherwise live action.
                    dependencies[fact["id"]] = memory_clock.action_revision(fact)
        for key, revision in required:
            if dependencies.get(key) != revision:
                raise Unavailable(f"#T{ident} 关联的约定 #A{key} 已变化或失效，请重新选择待办并核对命令")
    return dict(
        id=f"T{row['id']}",
        source="上次待办，尚无完成证据。核对当前状态，不代表授权",
        content=_title(row),
        linked=tuple(linked),
        dependencies=tuple(dependencies.items()),
        updated=row["updated"],
    )


def _transition(db, row, state, *, version=None):
    version = version if version is not None else time.time_ns()
    if version <= row["updated"] or not _advance(
        db, (row["route"], row["branch"]), row["topic"], row["goal"], version
    ):
        return False
    if state is None:
        db.execute("DELETE FROM handoff WHERE id=?", (row["id"],))
    else:
        db.execute("UPDATE handoff SET state=?, updated=? WHERE id=?", (state, version, row["id"]))
    return True


def forget(db, row):
    if not _transition(db, row, None):
        raise ValueError("任务已变化，请重新核对")


def manage(exp, args):
    if args == ["tasks"]:
        with exp._open() as db:
            rows = current(db, exp, all_states=True)
        return (
            "\n".join(f"T{r['id']} {status(r)} · {describe(r, exp)}" for r in rows)
            or "当前分支暂无任务记录"
        )
    if len(args) != 2 or args[0] not in ("done", "cancel") or (ref := parse(args[1])).kind != "T":
        raise ValueError("/memory tasks · done T1 · cancel T1 · forget T1")
    branch = branch_key(exp.root)
    with exp._open(create=True) as db:
        rows = current(db, exp, ident=ref.number)
        if not rows or rows[0]["branch"] != branch:
            raise ValueError("当前分支不存在该任务")
        state = "done" if args[0] == "done" else "cancelled"
        if not _transition(db, rows[0], state) or branch_key(exp.root) != branch:
            raise ValueError("任务已变化，请重新核对")
    return f"#{ref} {_STATES[state]}"
