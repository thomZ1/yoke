"""Revalidate memory at transport attempts, replies and dependent tool starts."""

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy

from .memory_ref import parse
from .memory_topics import command_keys
from .protocol import final_text
from .tools import Stop

_authorize = ContextVar("memory_send_authorization", default=None)
_extracting = ContextVar("memory_extraction", default=False)


class Changed(Exception):
    """Rebuild the extraction prompt and index map before another send."""


@contextmanager
def guarded(check, *, background=True):
    token = _authorize.set(check)
    status = _extracting.set(background)
    try:
        yield
    finally:
        _extracting.reset(status)
        _authorize.reset(token)


def extracting():
    return _extracting.get()


def authorize():
    if check := _authorize.get():
        check()


async def before_send(request):
    """HTTPX request hook. Runs after auth, including on retries inside an SDK."""
    authorize()


def protect(client):
    hooks = getattr(client, "event_hooks", None)
    if isinstance(hooks, dict) and before_send not in hooks["request"]:
        hooks["request"].append(before_send)


def _plain_reply(session, ids, items):
    # Already-sent facts can be forgotten while a reply is in flight. A final
    # text answer may still complete the turn and preserve unrelated evidence.
    if not items or any(item.get("type") not in ("reasoning", "message") for item in items):
        return False
    kinds = {parse(str(key)).kind for key in ids}
    if "T" in kinds or "G" in kinds and not session.project.learning.state()[1]:
        return False
    return bool(final_text(items))


def action_guard(session):
    """Bind this turn. Check ordinary commands only when a delivered test default matches."""
    from . import handoffs
    from .memory_flow import active_selection

    selection = getattr(session, "_selection", None)

    def check(command=None):
        if not selection:
            return
        reminder = selection.reminder
        required = set()
        if not reminder:
            if not command or not selection.test_actions:
                return
            keys = set(command_keys(command, prefixes=True))
            required = {(ref, key) for ref, key in selection.test_actions if key in keys}
            if not required:
                return
        try:
            preview = copy(session)
            if not session.project or active_selection(preview) is not selection:
                raise handoffs.Unavailable("任务范围已变化，请重新核对")
            if reminder:
                ident, updated = reminder
                handoffs.choose(
                    session.project.learning.exp, ident, updated=updated, required=selection.dependencies
                )
            else:
                refs = tuple(sorted({ref for ref, _ in required}))
                live = preview.recalled_block(required=refs)
                if not live or not required.issubset(live.test_actions):
                    labels = "、".join("#" + ref for ref in refs)
                    raise handoffs.Unavailable(f"测试约定 {labels} 已变化或失效，请核对命令后重试")
        except handoffs.Unavailable as error:
            raise Stop(3, str(error)) from error
        except (OSError, ValueError, sqlite3.Error) as error:
            raise Stop(3, "无法重新核验动作依据，请检查来源后重试") from error

    return check


@contextmanager
def foreground(session, blocks):
    """Recheck only the original delivery. Never refresh the live turn or count a retry."""
    experience = next((b for b in blocks if b and b.source == "experience"), None)
    project = next((b for b in blocks if b and b.source == "project"), None)
    if not experience and not project:
        yield lambda items: True
        return

    from .handoffs import Unavailable

    selection = getattr(session, "_selection", None)
    epoch = session.project.recall_epoch if project else None

    def check(items=None):
        try:
            if project and (
                session.project.recall_epoch != epoch or session.project.prompt() != project.text
            ):
                raise Stop(3, "项目指令或笔记已变化，请核对后重试")
            if experience:
                # active_selection may invalidate its caller on a branch switch.
                # A retry must still be checked against the original selection.
                preview = copy(session)
                current = preview.recalled_block(required=experience.ids)
                if getattr(preview, "_selection", None) is not selection:
                    raise Stop(3, "记忆范围已变化，请核对后重试")
                if current != experience:
                    if selection and _plain_reply(session, experience.ids, items):
                        return False
                    raise Stop(3, "召回的记忆已变化或失效，请核对后重试")
            return True
        except Unavailable as error:
            raise Stop(3, str(error)) from error
        except (OSError, ValueError, sqlite3.Error) as error:
            raise Stop(3, "无法重新核验记忆，请检查来源后重试") from error

    with guarded(check, background=False):
        check()
        yield check
