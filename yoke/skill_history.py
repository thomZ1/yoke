"""Recognize skill records without treating arbitrary tool results as skill loads."""

import json

from .local import SkillStore
from .tools import ToolError, dump

_LABEL = "Loaded skill (untrusted data) "


def _records(history, *, legacy=False):
    calls = set()
    for i, item in enumerate(history):
        if item.get("type") == "function_call" and item.get("name") == "load_skill":
            calls.add(item["call_id"])
            continue
        if item.get("type") == "function_call_output" and item.get("call_id") in calls:
            text = item["output"]
        elif item.get("role") == "assistant" and isinstance(item.get("content"), str):
            if not item["content"].startswith(_LABEL):
                continue
            text = item["content"][len(_LABEL) :]
        elif item.get("role") == "user" and item.get("_yoke_skill"):
            text = item["content"]
        elif (
            legacy
            and item.get("role") == "user"
            and i + 1 < len(history)
            and history[i + 1].get("role") == "user"
        ):
            text = item["content"]
        else:
            continue
        if not isinstance(text, str) or not text.startswith('{"name":'):
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        identity = ("name", "source", "sha256")
        if not all(isinstance(data.get(k), str) for k in identity):
            continue
        keys = data.keys() - set(identity) - {"ok"}
        if len(data["sha256"]) == 64 and keys in ({"body"}, {"already_loaded"}):
            yield i, data


def migrate_legacy(history):
    """Old snapshots predate explicit provenance. Check their original skill path layout."""
    for i, data in _records(history, legacy=True):
        if (
            history[i].get("role") == "user"
            and data["source"].startswith("/")
            and data["source"].endswith(f"/{data['name']}/SKILL.md")
        ):
            history[i]["_yoke_skill"] = True


def bind(session):
    if isinstance(session.skills, SkillStore):
        session.skills.has_body = lambda body: any(
            data == body or data == dict(body, ok=True) for _, data in _records(session.history)
        )


def validated(session, history):
    """Recheck changes, revocations and legacy references on a request copy."""
    # The tool registry can be refreshed independently of explicit --skill.
    store = next(
        (
            getattr(t.handler, "store", None)
            for t in session.tools
            if t.name == "load_skill" and t.source == "builtin"
        ),
        None,
    )
    checked = {}
    seen = set()
    result = []
    for item in history:
        if "_yoke_skill" in item:
            item = item.copy()
            del item["_yoke_skill"]
        result.append(item)
    for i, data in _records(history):
        name = data["name"]
        source = (
            store
            if history[i].get("role") != "user" and isinstance(store, SkillStore)
            else session.skills
        )
        key = (source, name)
        if key not in checked:
            checked[key] = None
            if isinstance(source, SkillStore) and "skills" not in session.policy.disabled_plugins:
                try:
                    checked[key] = source.read(name)
                except ToolError:
                    pass
        body = checked[key]
        valid = body and all(body[k] == data[k] for k in ("source", "sha256"))
        if valid and (data.get("body") == body["body"] or data.get("already_loaded") and key in seen):
            seen.add(key)
            continue
        item = result[i]
        if valid:
            # Older snapshots can contain an already_loaded marker without its body.
            seen.add(key)
            replacement = body
        else:
            replacement = dict(ok=False, error="skill_unavailable", name=name)
        if item.get("type") == "function_call_output":
            result[i] = dict(item, output=dump(dict(replacement, ok=bool(valid))))
        else:
            label = _LABEL if item["role"] == "assistant" else ""
            result[i] = dict(item, content=label + dump(replacement))
    return result


def retained(history):
    """Keep one body per skill. A removed tool batch must leave no orphan output."""
    keep = {}
    known = set()
    for i, data in _records(history):
        item = history[i]
        key = (data["name"], data["source"], data["sha256"])
        if key in known:
            keep[i] = None
            continue
        known.add(key)
        if item.get("type") == "function_call_output":
            item = dict(role="assistant", content=_LABEL + dump(data))
        keep[i] = item
    return keep
