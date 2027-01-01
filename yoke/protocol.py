"""Responses wire format and completed item validation, shared by SDK and SSE."""

from .tools import Stop


def management(threshold):
    if threshold:
        return dict(context_management=[dict(type="compaction", compact_threshold=threshold)])
    return {}


def namespace(specs):
    functions = [spec for spec in specs if spec["type"] == "function"]
    tools = (
        [dict(type="namespace", name="yoke", description="Yoke tools", tools=functions)]
        if functions
        else []
    )
    return tools + [spec for spec in specs if spec["type"] != "function"]


def functions(tools):
    for tool in tools:
        if tool.get("type") == "namespace":
            yield from tool["tools"]
        elif tool.get("type") == "function":
            yield tool


def discovered(history):
    for item in history:
        if item.get("type") == "tool_search_output":
            yield from functions(item["tools"])


def confirmed(status, items, *, hosted=False, search=False, compact=False):
    """No action can dispatch before validation of the entire completed response."""
    if status != "completed" or not isinstance(items, list):
        raise Stop(4, "incomplete_response")
    for item in items:
        if not isinstance(item, dict) or item.get("status", "completed") != "completed":
            raise Stop(4, "incomplete_response")
        kind = item.get("type")
        if kind in ("reasoning", "web_search_call" if hosted else "function_call"):
            continue
        if kind == "message":
            content = item.get("content")
            if (
                item.get("phase") not in (None, "commentary", "final_answer")
                or not isinstance(content, list)
                or any(
                    not isinstance(p, dict)
                    or not p.get("type")
                    or (p["type"] == "output_text" and not isinstance(p.get("text"), str))
                    for p in content
                )
            ):
                raise Stop(4, "invalid_message")
            continue
        if search and kind == "tool_search_call" and item.get("execution") == "client":
            if isinstance(item.get("arguments"), dict):
                continue
        if compact and kind in ("compaction", "configuration_update"):
            if kind != "compaction" or (
                isinstance(item.get("encrypted_content"), str) and item["encrypted_content"]
            ):
                continue
        raise Stop(4, "incomplete_response")
    return items


def final_text(items):
    messages = [i for i in items if i.get("type") == "message"]
    final = [i for i in messages if i.get("phase") == "final_answer"]
    return "".join(
        part["text"]
        for item in final or messages
        if item.get("phase") in (None, "final_answer")
        for part in item["content"]
        if part["type"] == "output_text"
    ).strip()
