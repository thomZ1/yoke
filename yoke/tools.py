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


async def authorize(session, tool, call, skip, meta):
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
    if session.unresolved and tool.effect in ("input", "write"):
        raise ToolError("denied", "Check unresolved writes before starting a new session")
    if session.verifier:
        session.verifier.before(name, args)
    resource = tool.prepare(**args) if tool.prepare else None
    ask = policy.needs_approval(tool, args) if policy else tool.effect != "read"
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
        if (
            allowed == "session"
            and policy
            and tool.source == "builtin"
            and name == "shell"
            and policy.approval != "always"
        ):
            policy.grants.add(args["command"])
    return args


async def dispatch(session, call, table, skip):
    """An acknowledged call gets one output. Interrupted writes remain unresolved."""
    name, cid = call["name"], call["call_id"]
    tool = table.get(name)
    meta = dict(name=name, call_id=cid, source=tool.source if tool else "unknown")
    session.emit("tool.request", **meta)
    begin, started = session.tick(), False
    try:
        args = await authorize(session, tool, call, skip, meta)
        try:
            session.emit(
                "tool.start",
                digest=hashlib.sha256(dump(args).encode()).hexdigest(),
                effect=tool.effect,
                **meta,
            )
        except OSError:
            raise ToolError("audit_failure", "Failed to record action", True)
        started = True
        budget = session.cfg.get("tool_seconds", 15)
        if tool.source == "builtin" and name in ("shell", "shell_network", "pip_install"):
            budget = session.cfg.get("shell", {}).get("timeout", 120) + 5
        async with asyncio.timeout(budget):
            data = await tool.handler(**args)
        # A locally indexed skill is bounded at load time and returned only once.
        skill = tool.source == "builtin" and name == "load_skill"
        result, short = output(cid, dict(data, ok=True), limit=256 * 1024 if skill else 8192)
        if session.verifier:
            session.verifier.record(name, args, data)
        if tool.source == "builtin" and data.get("exit_code") is not None:
            meta["exit_code"] = data["exit_code"]
        session.emit("tool.end", status="ok", truncated=short, duration=session.tick() - begin, **meta)
        session.history.append(result)
        session.pending.pop(cid, None)
        return True
    except (asyncio.CancelledError, KeyboardInterrupt):
        if started and tool.effect in ("input", "write"):
            session.uncertain.add(cid)
        raise
    except Exception as exc:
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
        close_call(session, call, code, str(error))
        if code == "missing_key":
            raise Stop(2, code)
        if code == "denied":
            if started and name == "shell" and tool.source == "builtin":
                raise Stop(3, f"{code} · {error}")
            if started and name.startswith("computer_ax_") and tool.source == "builtin":
                raise Stop(3, f"{code} · {error} · yoke doctor")
            raise Stop(3, code)
        if uncertain:
            session.uncertain.add(cid)
        if uncertain or error.terminal:
            raise Stop(4, code + (": " + str(error) if code == "verification_required" else ""))
        return False


def close_call(session, call, code, message):
    cid = call["call_id"]
    session.history.append(output(cid, dict(ok=False, error=code, message=message))[0])
    session.pending.pop(cid, None)
    session.emit("tool.end", name=call["name"], call_id=cid, status=code)
