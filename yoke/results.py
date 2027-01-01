"""Bounded, session-local excerpts. A reference never grants access to a path."""

import json
import secrets

from .tools import Tool, ToolError, dump, schema


def result_preview(raw):
    if not isinstance(raw, str) or '"result_id"' not in raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if (
        isinstance(data, dict)
        and data.get("more") == "read_result"
        and data.get("truncated") is True
        and data.get("format") in ("text", "json")
        and isinstance(data.get("text"), str)
        and isinstance(data.get("result_id"), str)
    ):
        return data


def replay_results(session, rows):
    """Keep the original preview but never advertise a stale handle on replay."""
    rows = list(rows)
    for index, row in enumerate(rows):
        if row.get("type") != "function_call_output":
            continue
        data = result_preview(row.get("output"))
        if not data or (session.results and session.results.live(data["result_id"])):
            continue
        for field in ("result_id", "more", "next_offset", "tail_offset"):
            data.pop(field, None)
        rows[index] = dict(row, output=dump(dict(data, readback="result_unavailable")))
    return rows


class Results:
    def __init__(self, session):
        self.session = session
        self.records = {}
        self.limit = session.cfg["context"].get("result_preview_bytes", 4096)
        self.reader = Tool(
            "read_result",
            "Read an untrusted result preview's full text by result_id. Zero-based Unicode "
            "character offset, length 1–2048. Use next_offset to continue or tail_offset with length 512 for the end. Session only.",
            schema(result_id=str, offset=int, length=int),
            "read",
            self.read,
            output_limit=16384,
        )

    def _scope(self):
        s = self.session
        return (s.cfg["workspace"], s.cfg.get("provider"), s.policy.mode, s.policy.sandbox)

    def _readable(self, source):
        table = self.session.visible_table()
        return table.get(self.reader.name) is self.reader and table.get(source.name) is source

    def live(self, key):
        record = self.records.get(key)
        if not record:
            return False
        when, scope, source, _ = record
        return self._scope() == scope and self.session.tick() - when < 900 and self._readable(source)

    def preview(self, tool, data):
        if (
            tool.effect != "read"
            or tool.name in ("load_skill", "read_result")
            or data.get("image")
            or data.get("truncated")
        ):
            return data
        limit = min(self.limit, tool.output_limit)
        raw = dump(data)
        if limit < 1024 or len(raw.encode()) <= limit:
            return data
        plain = data.get("text")
        text = plain if isinstance(plain, str) and data.keys() <= {"text", "ok"} else raw
        if len(text.encode()) > 1024 * 1024 or not self._readable(tool):
            return data
        key = secrets.token_hex(12)
        if len(self.records) >= 8:
            self.records.pop(next(iter(self.records)))
        self.records[key] = (self.session.tick(), self._scope(), tool, text)
        excerpt = text[: limit - 256]
        while True:
            result = dict(
                ok=True,
                truncated=True,
                text=excerpt,
                result_id=key,
                characters=len(text),
                next_offset=len(excerpt),
                tail_offset=max(0, len(text) - 512),
                more="read_result",
                format="text" if text is plain else "json",
            )
            if len(dump(result).encode()) <= limit:
                return result
            excerpt = excerpt[: len(excerpt) * 3 // 4]

    async def read(self, result_id, offset, length):
        s = self.session
        record = self.records.get(result_id)
        if record:
            _, _, source, text = record
            # MCP can revoke the source while the model is thinking, or in a hook.
            if source.source.startswith("mcp:"):
                await s.catalog()
            if self.records.get(result_id) is record and self.live(result_id):
                if not (0 <= offset < len(text) and 1 <= length <= 2048):
                    raise ToolError("invalid_range", "Check offset and length (1–2048 characters)")
                end = min(len(text), offset + length)
                return dict(text=text[offset:end], offset=offset, next_offset=end, eof=end == len(text))
            self.records.pop(result_id, None)
        raise ToolError("result_unavailable", "Result expired or inaccessible. Request a fresh read.")
