"""Per-turn selection, workspace learning and the legacy local candidate mode."""

import re
import sqlite3
import time
import unicodedata
from dataclasses import dataclass

from . import handoffs, memory_extract
from .memory_guard import branch_key
from .memory_manage import feedback
from .memory_rank import limit, rank
from .memory_ref import Ref, parse
from .memory_topics import PREFERENCES, classify
from .tools import Stop

_CONTINUE = re.compile(
    r"(?:请)?(?:继续(?:吧|做|执行|上次的任务|下一步)?|下一步|接着(?:做|来)?|照上次做)"
    r"|(?:please )?(?:continue|go on|keep going|next(?: step)?|resume|proceed)",
    re.I,
)


@dataclass
class _Selection:
    task: dict | None
    scope: tuple
    anchor: str
    followup: bool
    ids: tuple[Ref, ...] = ()
    sent: frozenset[Ref] = frozenset()
    reminder: tuple[int, int] | None = None
    overrides: frozenset[tuple[str, str]] = frozenset()
    linked: tuple[tuple[int, bytes], ...] = ()
    test_actions: frozenset[tuple[str, bytes]] = frozenset()
    dependencies: frozenset[tuple[int, bytes]] = frozenset()


def _scope(session, project):
    return (
        project,
        project.recall_epoch,
        branch_key(project.experience.root),
        (session.task or {}).get("goal"),
    )


@dataclass(frozen=True)
class Submission:
    """Freeze write evidence at Enter. Read selection belongs to the eventual turn."""

    text: str
    scope: tuple
    capture: object

    @staticmethod
    def scope_for(session):
        cfg = session.cfg
        root = cfg["workspace"].resolve()
        return root, branch_key(root), cfg["provider"], cfg.get("route_id"), cfg.get("model")

    @classmethod
    def collect(cls, session, text, *, new_chat=False):
        stamp = time.time_ns()
        scope = cls.scope_for(session)
        if new_chat and not scope[1]:
            raise ValueError("无法核对分支，追问保留在输入框")
        capture = None
        if session.project and not session.cfg.get("_child"):
            task = None if new_chat else session.task
            capture = session.project.learning.capture(task, text, stamp)
            if capture and capture.scope[1] != scope[1]:
                raise ValueError("提交时分支已变化，请重新核对")
        return cls(text, scope, capture)

    def matches(self, session):
        return session is not None and self.scope == self.scope_for(session)


def begin_memory(session, text, submission=None):
    previous = getattr(session, "_selection", None)
    session._selection = None
    project = session.project
    session._capture = None
    if session.cfg.get("_child") or not project:
        return
    if not project.recall_enabled and _TASK_REF.fullmatch(text.strip()):
        session.experience_block = session.experience_anchor = None
        raise Stop(3, "本会话召回已关闭，请用 /memory recall on 后重新选择待办")
    if submission is not None:
        if submission.text != text or not submission.matches(session):
            raise Stop(3, "记忆范围已变化，输入未发送")
        session._capture = submission.capture
    elif learning := getattr(project, "learning", None):
        try:
            session._capture = learning.capture(session.task, text, time.time_ns())
        except handoffs.Unavailable as error:
            session.experience_block = session.experience_anchor = None
            raise Stop(3, str(error)) from error
    if not project.recall_enabled:
        return
    scope = _scope(session, project)
    followup = bool(_CONTINUE.fullmatch(text.strip().rstrip("。！!.")))
    selection = _Selection(session.task, scope, "" if followup else text[:2048], followup)
    if not project.guard.sensitive(text):
        selection.overrides = memory_extract.overrides(text)
    if (
        followup
        and scope[2] is not None
        and previous
        and previous.task is session.task
        and previous.scope == scope
    ):
        selection.anchor, selection.ids = previous.anchor, previous.ids
        selection.reminder = previous.reminder
    elif followup and previous and previous.reminder and not session.task:
        session.experience_block = session.experience_anchor = None
        raise Stop(3, "任务范围已变化，请用 /memory tasks 重新选择")
    session._selection = selection


def active_selection(session):
    selection = getattr(session, "_selection", None)
    if not selection:
        return None
    project = session.project
    if (
        not project.recall_enabled
        or selection.task is not session.task
        or selection.scope != _scope(session, project)
    ):
        session._selection = None
        return None
    return selection


_TASK_REF = re.compile(
    r"(?:(?:请)?(?:继续|选择?|接着做)|(?:please )?(?:resume|continue))?\s*(#?T[0-9]+)[。！! .]*",
    re.I,
)


def _task_ref(anchor):
    if match := _TASK_REF.fullmatch(anchor.strip()):
        try:
            return parse(match[1])
        except ValueError as error:
            raise handoffs.Unavailable("待办编号无效，请用 /memory tasks 核对") from error


def recall_memory(session, project, query, *, tree=None, required=()):
    if tree is not None:
        return limit(rank(project, query, tree=tree), required)
    previous = getattr(session, "_selection", None)
    selection = active_selection(session)
    if not selection:
        if previous and (previous.reminder or _task_ref(previous.anchor)):
            raise handoffs.Unavailable("任务范围已变化，请用 /memory tasks 重新选择")
        return []
    preferred = ()
    if selection.followup:
        terms = [selection.anchor]
        if task := session.task:
            index = len(task["evidence"])
            terms += [task["goal"], *task["steps"][index : index + 1]]
        query = " ".join(terms)
        preferred = selection.ids
    # Carry selection IDs, never record bodies. Recheck expiry, sources and secrets.
    items = []
    linked = ()
    ref = _task_ref(selection.anchor)
    if ref and session.task:
        raise handoffs.Unavailable(f"当前有进行中的 /task，无法同时续做 #{ref}")
    if ref or not session.task and selection.followup:
        ident = ref.number if ref else None
        ident, updated = selection.reminder or (ident, None)
        if reminder := handoffs.choose(
            project.learning.exp, ident, updated=updated, required=selection.dependencies
        ):
            linked = reminder.pop("linked")
            dependencies = reminder.pop("dependencies")
            if not required:
                selection.linked = dependencies
            items.append(reminder)
            selection.reminder = (parse(reminder["id"]).number, reminder.pop("updated"))
            query = reminder["content"]
    items.extend(
        rank(project, query, selection.scope[2], preferred, linked, overrides=selection.overrides)
    )
    return limit(items, required)


def record_recall(session, blocks):
    """Follow up on the last delivery. Allow feedback on any delivery this turn."""
    block = next((b for b in blocks if b and b.source == "experience"), None)
    ids = block.ids if block else ()
    selection = active_selection(session)
    if selection:
        selection.ids = tuple(parse(str(i)) for i in ids)
        if block and not selection.reminder:
            selection.test_actions |= frozenset(block.test_actions)
        # A preview or an omitted block must never bind a tool to an unseen record.
        selection.dependencies |= frozenset(
            (key, revision) for key, revision in selection.linked if Ref("A", key) in selection.ids
        )
        fresh = tuple(ref for ref in selection.ids if ref not in selection.sent)
        selection.sent = selection.sent.union(fresh)
        if fresh:
            session.project.learning.delivered(fresh)
        ids = tuple(ref.wire for ref in fresh)
    if ids:
        session.emit("memory.recall", ids=list(ids))


def record_feedback(session, ident, result):
    ref = parse(ident)
    selection = active_selection(session)
    if ref.kind == "T" or not selection or ref not in selection.sent:
        raise ValueError("只能评价本轮实际召回的经验 ID")
    message = feedback(session.project, ref, result)
    if result == "wrong":
        selection.sent -= {ref}
    return message.replace("#", "#" + ref.kind, 1)


def _eligible(session):
    project = getattr(session, "project", None)
    return (
        project
        and project.auto_propose
        and project.recall_enabled
        and not session.cfg.get("_child")
        and not session.unresolved
        and not session.review
    )


# Limit automatic preference capture to direct, single-sentence declarations on known topics.
_PREFERENCE = re.compile(
    r"(?:请?记住[：:，, ]*)?(?:我(?:更)?(?:偏好|喜欢|希望以后)|以后请)"
    r"|(?:remember[,: ]+)?i prefer ",
    re.I,
)
_AUTHORITY = re.compile(
    r"授权|权限|审批|无需|免确认|自动|允许|同意|密码|密钥|令牌|"
    r"authori[zs]|allow|approv|permission|without|password|secret|token",
    re.I,
)


def finish_memory(session, text):
    """Run only for a completed main turn. Never inspect assistant/tool output."""
    if (
        not session.cfg.get("_child")
        and not session.unresolved
        and not session.review
        and (learning := getattr(session.project, "learning", None))
    ):
        try:
            if learning.finish(session, text):
                return
        except (OSError, ValueError, sqlite3.Error):
            session.emit("memory.learning", status="unavailable", reason="project_store")
            return
    if not _eligible(session) or len(text) > 240:
        return
    value = unicodedata.normalize("NFKC", text).strip().rstrip(".!。")
    if (
        not _PREFERENCE.match(value)
        or not value.isprintable()
        or re.search(r"[。.!?？;]", value)
        or _AUTHORITY.search(value)
        or session.project.guard.sensitive(text)
    ):
        return
    topic = classify(value)
    if topic and topic[0] in PREFERENCES:
        facet = topic[0]
        try:
            session.project.experience.change(["propose", "用户偏好", value], facet=facet)
        except (ValueError, OSError, sqlite3.Error):
            session.emit("memory.candidate", status="skipped")
        else:
            session.emit("memory.candidate", status="recorded")


def capture_verified(session):
    proposal = getattr(session, "proposal", None)
    if not proposal or not proposal.published or not proposal.verified_test:
        raise ValueError("请先用 /worktree check 验证并应用提案")
    verified = proposal.verified_sources
    if not proposal.after or set(verified) != {*proposal.after, proposal.verified_test}:
        raise ValueError("验证来源不完整")
    target = "、".join(proposal.after)
    fact = f"{target} 在隔离副本通过 {proposal.verified_test}，仅适用于已验证的文件版本"
    return session.project.change(["propose", proposal.token, fact], verified=verified)


def auto_capture_verified(session):
    project = session.project
    if project and not session.cfg.get("_child") and not session.unresolved and not session.review:
        try:
            if project.learning.state()[0]:
                proposal = session.proposal
                sources = proposal.verified_sources
                branch = branch_key(project.experience.root)
                if (
                    not branch
                    or not proposal.published
                    or not proposal.verified_test
                    or not proposal.after
                    or set(sources) != {*proposal.after, proposal.verified_test}
                ):
                    raise ValueError
                fact = f"{'、'.join(proposal.after)} 在隔离副本通过 {proposal.verified_test}，仅适用于已验证版本"
                ident = project.learning.exp.learn(
                    "repair:" + proposal.verified_test,
                    fact,
                    source="已验证修复",
                    branch=branch,
                    version=time.time_ns(),
                    verified=sources,
                )
                return f"已自动记住修复经验 #A{ident}" if ident else "未新增修复经验"
        except (ValueError, OSError, sqlite3.Error):
            return "修复经验未保存，请核对来源"
    if _eligible(session):
        try:
            return capture_verified(session)
        except (ValueError, OSError, sqlite3.Error):
            return "经验候选未保存，请检查来源和记忆库"
    return None
