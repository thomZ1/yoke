"""Resolve a batch once, recheck scope under lock and render its effects."""

import json
import re
import sqlite3
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from . import handoffs, memory_sources
from .experience import Experience
from .memory_guard import branch_key
from .memory_ref import USAGE, Ref, parse

_ORIGINS = {
    "direct": "用户约定",
    "background": "后台提炼",
    "manual": "手工提交",
    "verified": "验证记录",
    "legacy": "历史记录",
}


@dataclass
class Target:
    db: sqlite3.Connection
    store: Experience
    ref: Ref
    row: sqlite3.Row

    def forget(self):
        if self.ref.kind == "T":
            handoffs.forget(self.db, self.row)
        else:
            self.store.forget(self.db, self.row)

    def remove_source(self, number, preview):
        plan = memory_sources.plan(self.db, self.ref, number)
        effect = (
            f"保留记录及其余 {plan.remaining} 条来源"
            if plan.remaining
            else "最后一条来源，整条记录一并撤销"
        )
        if preview:
            return f"预览 #{self.ref} · 移除 S{number} · {effect}（未修改）"
        plan.apply(self.db, self.store, self.row)
        return f"#{self.ref} 已移除 S{number} · {effect}"


def _describe(source):
    stamp = (
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(source.captured / 1e9))
        if source.captured
        else "未登记采集时间"
    )
    return f"S{source.number} {_ORIGINS.get(source.origin, '记录')} · {stamp}"


def _show(target, preview):
    ref, row, store = target.ref, target.row, target.store
    label = f"#{ref} · {ref.label}"
    if ref.kind == "T":
        state = handoffs.status(row)
        return f"{label} · 当前分支与服务 · {state} · {handoffs.describe(row, store)}" + (
            " · 仅删除任务，保留经验" if preview else ""
        )
    data = dict(row)
    scope = {"G": "共享 · 当前服务", "A": "当前分支与服务", "": "当前工作区"}[ref.kind]
    reason = store.issue(row)
    if not reason and row["expires"] is not None and row["expires"] <= time.time():
        reason = "已过期"
    if reason:
        state = f"{reason} · 已隔离"
    elif row["expires"] is None:
        state = "待重新确认" if data.get("wrong") else "候选"
    else:
        state = "生效中"
    lines = [f"{label} · {scope} · {state}"]
    if data.get("version") and row["expires"]:
        lines.append("有效期至 " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["expires"])))
    if not reason:
        lines.append(f"来源：{row['source']} · {row['content']}")
        files = json.loads(data.get("bindings") or "{}")
        if files and not store.guard.sensitive(" ".join(files)):
            lines.append("核验文件：" + "、".join(files))
    if prior := memory_sources.previous(target.db, ref.number):
        lines.append(f"替代 #{ref.kind}{prior}")
    sources = memory_sources.sources(target.db, ref.number)
    if preview:
        lines.append(
            f"将删除正文及 {len(sources)} 条来源"
            + ("，撤销索引与该主题旧提炼" if data.get("version") else "")
        )
    else:
        lines.extend(map(_describe, sources))
    return "\n".join(lines)


@contextmanager
def _batch(project, stores, write):
    learning = project.learning
    branch = branch_key(project.experience.root)
    if learning.shared in stores and not learning.state()[1]:
        raise ValueError("当前工作区未启用个人偏好共享")

    def check_branch():
        if branch != branch_key(project.experience.root):
            raise ValueError("分支已变化，请重新核对记忆范围")

    with ExitStack() as permissions, ExitStack() as transactions:
        opened = {}
        for store in stores:
            if not store.path.exists():
                raise ValueError("指定的记忆不存在")
            db = transactions.enter_context(store._open(create=write))
            if not write:
                db.execute("BEGIN")
            opened[store] = db
        if learning.shared in stores:
            permissions.enter_context(learning.sharing())
        check_branch()
        yield opened, branch
        check_branch()


def feedback(project, ref, result):
    store = ref.store(project)
    with _batch(project, [store], True) as (opened, _):
        return store.rate(opened[store], ref.number, result)


def manage(project, args, *, personal=False):
    op, *ids = args
    source = op in ("preview-source", "forget-source")
    if not ids or (source and len(ids) != 2) or (op == "show" and len(ids) != 1):
        raise ValueError(USAGE)
    if source:
        token = ids.pop().upper()
        if not re.fullmatch(r"S(?:0|[1-9][0-9]{0,18})", token):
            raise ValueError(USAGE)
    refs = list(dict.fromkeys(parse(text, personal=personal) for text in ids))
    if source and refs[0].kind == "T":
        raise ValueError("任务请使用 forget T编号")
    preview = op.startswith("preview")
    write = op in ("forget", "forget-source")
    stores = {}
    for ref in refs:
        stores.setdefault(ref.store(project), []).append(str(ref))
    commands = ["/memory forget " + " ".join(group) for group in stores.values()]
    if write and len(stores) > 1:
        raise ValueError("跨库仅支持 preview，请分库执行（未修改）\n" + "\n".join(commands))
    with _batch(project, stores, write) as (opened, branch):
        targets = []
        for ref in refs:
            store = ref.store(project)
            db = opened[store]
            if ref.kind == "T":
                row = next(iter(handoffs.current(db, store, ident=ref.number)), None)
            else:
                row = store.lookup(db, ref.number, branch)
            if row:
                targets.append(Target(db, store, ref, row))
                continue
            if ref.kind in ("A", "G") and (
                link := memory_sources.replacement(
                    db, ref.number, store.route, None if ref.kind == "G" else branch
                )
            ):
                successor = f"已由 #{ref.kind}{link[0]} 替代" if link[0] else "已停用，暂无替代"
                message = f"#{ref} {successor}，旧编号不可操作"
                if op == "show":
                    return message
                raise ValueError(message)
            raise ValueError(f"#{ref} 在当前范围不存在")
        if source:
            return targets[0].remove_source(int(token[1:]), preview)
        if not write:
            lines = [_show(target, preview) for target in targets]
            if preview:
                lines.insert(0, f"预览 {len(lines)} 条 · 未修改 · 原始会话和已发请求不受影响")
                if len(stores) > 1:
                    lines.extend(["请分库执行", *commands])
            return "\n".join(lines)
        for target in targets:
            target.forget()
        return "已忘记 " + "、".join(f"#{ref} {ref.label}" for ref in refs)
