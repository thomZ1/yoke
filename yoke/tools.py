"""Tool contracts, policy checks, invocation and result encoding."""

import asyncio
import hashlib
import json
from dataclasses import dataclass
from typing import Callable

import jsonschema


def schema(**fields):
    kinds = {str: "string", int: "integer", bool: "boolean"}
    return dict(
        type="object",
        additionalProperties=False,
        required=list(fields),
        properties={k: {"type": kinds[v]} for k, v in fields.items()},
    )


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    effect: str
    handler: Callable
    source: str = "builtin"
    prepare: Callable | None = None
    output_limit: int = 8192
    review: Callable | None = None

    def spec(self):
        return dict(
            type="function",
            name=self.name,
            parameters=self.schema,
            description=self.description,
            strict=self.source == "builtin",
        )


class ToolError(Exception):
    def __init__(self, code, message, terminal=False):
        super().__init__(message)
        self.code, self.terminal = code, terminal


class Stop(Exception):
    def __init__(self, code, reason):
        self.code, self.reason = code, reason


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)


def output(cid, data, *, limit=8192):
    data = data.copy()
    image = data.pop("image", None)
    raw = dump(data).encode()
    short = len(raw) > limit or data.get("truncated", False)
    text = raw.decode()
    if len(raw) > limit:
        excerpt = data.get("text", text)
        size = data.get("original_bytes", len(excerpt.encode()))
        while len(text.encode()) > limit:
            excerpt = excerpt[: min(limit - 292, len(excerpt) * 9 // 10)]
            text = dump(dict(truncated=True, original_bytes=size, bytes=size, text=excerpt))
    if image:
        if len(image) > 1398200:
            raise ToolError("image_limit", "Image exceeds 1 MiB", True)
        text = [dict(type="input_text", text=text), dict(type="input_image", image_url=image)]
    return dict(type="function_call_output", call_id=cid, output=text), short


async def authorize(session, tool, call, skip, meta, check_action=None):
    """Validate first. A changed target after confirmation invalidates the approval."""
    name = call["name"]
    policy = getattr(session, "policy", None)
    if policy:
        policy.check(name, tool)
    if not tool:
        raise ToolError("unknown_tool", "Use a declared tool")
    try:
        args = json.loads(call["arguments"])
        if not isinstance(args, dict):
            raise ValueError()
        jsonschema.validate(args, tool.schema)
    except (KeyError, ValueError, TypeError, jsonschema.ValidationError):
        raise ToolError("invalid_args", "Check arguments against schema")
    if skip and tool.effect != "read":
        raise ToolError("skipped", "Retry separately after checking previous result")
    if tool.effect not in {"read", "input", "write", "network", "screen"}:
        raise ToolError("denied", "Forbidden action")
    if getattr(session, "review", None) and not is_observation(tool):
        raise ToolError("verification_required", "Only approved window observations are allowed")
    if session.unresolved and tool.effect in ("input", "write"):
        raise ToolError("denied", "Check unresolved writes before starting a new session")
    if session.verifier:
        session.verifier.before(name, args)
    if hooks := getattr(session, "cfg", {}).get("_hooks"):
        await hooks.emit("before_tool", name)
        if check_action:
            check_action()
    resource = tool.prepare(**args) if tool.prepare else None
    ask, grant = policy.decide(tool, args, resource, meta) if policy else (tool.effect != "read", None)
    session.emit("policy.decision", decision="ask" if ask else "allow", **meta)
    if ask:
        allowed = await session.approve(tool, args, resource)
        session.emit("approval", allowed=bool(allowed), **meta)
        if not allowed:
            raise ToolError("denied", "Permission required or refused")
        if policy:
            policy.check(name, tool)
        if tool.prepare and tool.prepare(**args) != resource:
            raise ToolError("denied", "Target changed")
    # No further awaits between the final check, grant commit and tool start.
    if check_action:
        command = args.get("command") if name in ("shell", "shell_network", "process_start") else None
        check_action(command)
    if ask and grant and allowed in ("session", "task"):
        grants = policy.grants if allowed == "session" else policy.task_grants
        grants.add(grant)
        session.emit("grant.created", duration_scope=allowed, **meta)
    if tool.source == "mcp:computer-use" and getattr(policy, "desktop", None):
        from . import desktop_access

        desktop_access.commit(session, tool, resource, ask, meta)
    return args


def is_observation(tool):
    return tool.source == "mcp:computer-use" and tool.effect == "screen" and tool.prepare is not None


async def dispatch(session, call, table, skip, check_action=None):
    """An acknowledged call gets one output. Interrupted writes remain unresolved."""
    name, cid = call["name"], call["call_id"]
    tool = table.get(name)
    meta = dict(name=name, call_id=cid, source=tool.source if tool else "unknown")
    if check_action:
        check_action()
    session.emit("tool.request", **meta)
    begin, started = session.tick(), False
    review = None
    hooks = getattr(session, "cfg", {}).get("_hooks")
    try:
        args = await authorize(session, tool, call, skip, meta, check_action)
        if tool.review:
            target = tool.prepare(**args)
            review = tool.review(cid, args, target)
        try:
            session.emit(
                "tool.start",
                digest=hashlib.sha256(dump(args).encode()).hexdigest(),
                effect=tool.effect,
                **meta,
            )
        except OSError:
            raise ToolError("audit_failure", "Failed to record action", True)
        if tool.effect in ("input", "write") and getattr(session, "memory", None):
            session.memory.save(cid)
        started = True
        budget = session.cfg.get("tool_seconds", 15)
        if tool.source == "builtin" and name in ("shell", "shell_network", "pip_install"):
            budget = session.cfg.get("shell", {}).get("timeout", 120) + 5
        if name == "parallel_agents" and tool.source == "builtin":
            budget = 95
        async with asyncio.timeout(budget):
            data = await tool.handler(**args)
        if (
            tool.review
            and "action" in meta
            and name in ("mcp__computer-use__set_value", "mcp__computer-use__type_text")
        ):
            session.policy.desktop.edited(target)
        if review and review.expect:
            session.review = review
            session.uncertain.add(cid)
            data = dict(verification="observe_required", **data)
        elif getattr(session, "review", None) and is_observation(tool):
            check = session.review
            if check.matches(tool.name, tool.prepare(**args), data):
                session.emit("tool.reviewed", call_id=check.cid, evidence=cid)
                session.uncertain.discard(check.cid)
                session.review = None
                data = dict(verification="matched", **data)
            else:
                data = dict(verification="unconfirmed", **data)
        payload = dict(data, ok=True)
        if store := getattr(session, "results", None):
            payload = store.preview(tool, payload)
        result, short = output(cid, payload, limit=tool.output_limit)
        if session.verifier:
            session.verifier.record(name, args, data)
        if tool.source == "builtin" and data.get("exit_code") is not None:
            meta["exit_code"] = data["exit_code"]
            if name == "process_stop":
                meta["process_status"] = data.get("status")
        status = "awaiting_review" if review and review.expect else "ok"
        session.emit("tool.end", status=status, truncated=short, duration=session.tick() - begin, **meta)
        session.history.append(result)
        session.pending.pop(cid, None)
        if hooks:
            await hooks.emit("after_tool", name, status)
        return True
    except (asyncio.CancelledError, KeyboardInterrupt):
        if cid in session.pending and started and tool.effect in ("input", "write"):
            session.uncertain.add(cid)
        raise
    except Exception as exc:
        if not started and isinstance(exc, Stop):
            raise  # Session closes the whole remaining batch as skipped.
        error = (
            exc
            if isinstance(exc, ToolError)
            else ToolError("timeout" if isinstance(exc, TimeoutError) else "tool_failure", "Tool failed")
        )
        uncertain = (
            started and tool.effect in ("write", "input") and error.code not in ("denied", "stale_frame")
        )
        code = "unknown_effect" if uncertain else error.code
        if code == "denied":
            session.emit("policy.decision", decision="deny", **meta)
        if uncertain:
            session.uncertain.add(cid)
        if uncertain and review:
            session.review = review
            close_call(session, call, code, "Observe only. Never repeat the action.", cause=error.code)
        else:
            close_call(session, call, code, str(error))
        if hooks:
            await hooks.emit("tool_error", name[:128], code)
        if code == "missing_key":
            raise Stop(2, code)
        if code == "denied":
            if str(error).startswith("Plugin ") or name in (
                "edit_file",
                "apply_patch",
                "file_diff",
                "rollback_file",
            ):
                raise Stop(3, f"denied · {error}")
            if started and name in ("shell", "web_fetch", "web_search") and tool.source == "builtin":
                raise Stop(3, f"{code} · {error}")
            raise Stop(3, code)
        if uncertain and review:
            return False
        if uncertain or error.terminal:
            raise Stop(4, code + (": " + str(error) if code == "verification_required" else ""))
        return False


def close_call(session, call, code, message, **details):
    cid = call["call_id"]
    session.history.append(output(cid, dict(ok=False, error=code, message=message, **details))[0])
    session.pending.pop(cid, None)
    session.emit("tool.end", name=call["name"], call_id=cid, status=code)
