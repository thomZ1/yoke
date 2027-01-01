"""Client-side search over an already authorized catalogue. No provider executes tools."""

import json
import re
import time
from collections import Counter, defaultdict

from .protocol import discovered, functions, namespace
from .tools import Stop, Tool, dump, schema

# Expand search text only, never rewrite user messages or tool arguments.
_ALIASES = {
    "浏览器": "browser",
    "网页": "browser",
    "页面": "browser",
    "截图": "screenshot",
    "截个图": "screenshot",
    "截屏": "screenshot",
    "快照": "snapshot",
    "导航": "navigate",
    "网址": "browser",
    "窗口": "computer",
    "桌面": "computer",
    "点击": "click",
    "单击": "click",
    "点一下": "click",
    "滚动": "scroll",
    "拖动": "drag",
    "按键": "press key",
    "javascript": "js",
    "版本": "version",
    "库存": "inventory",
}
_HINTS = {
    "computer-use": "桌面窗口",
    "playwright": "网页浏览器",
    "browser": "网页浏览器",
    "node_repl": "脚本 JS",
}


def _directory(deferred, *, actions, budget):
    """Show visible services first, then action names while space permits."""
    groups = defaultdict(list)
    for name, tool in sorted(deferred.items()):
        server = tool.source[4:]
        groups[server].append(name.removeprefix(f"mcp__{server}__"))
    labels = [f"{n} ({_HINTS[n]})" if n in _HINTS else n for n in groups]
    text = "Find deferred tools by name or keywords before use. Search to load definitions. Servers: "
    text += ", ".join(labels)
    if actions:
        for server, names in groups.items():
            text += ". " + server + ": " + ",".join(names)
            if len(text.encode()) > budget:
                break
    if len(text.encode()) <= budget:
        return text
    # Cut between entries, not in a name.
    return text.encode()[: budget - 3].decode(errors="ignore").rsplit(",", 1)[0] + "..."


def _terms(value):
    return set(re.findall(r"[^\W_]+", value.casefold()))


def ranked(table, query, recent=(), *, preselect=False):
    """Prefer exact names, then matching tokens in names, servers and descriptions."""
    # Index labels can be sent as-is. A shared verb such as "get" must not
    # pull in unrelated schemas when every requested identifier resolves.
    query = query.casefold().strip()
    requested = set(re.split(r"[\s,，、;；]+", query))
    unmatched = requested.copy()
    hits = []
    for name in sorted(table):
        keys = {name.casefold(), name.split("__", 2)[-1].casefold()}
        if requested & keys:
            hits.append(name)
            unmatched -= keys
    # A revoked full name must not silently resolve to another server.
    if all(name.startswith("mcp__") for name in unmatched):
        return hits
    terms = _terms(query)
    for alias, extra in _ALIASES.items():
        if alias in query:
            terms.update(extra.split())
    if terms & {"browser", "http", "https"} and ("打开" in query or "访问" in query):
        terms.update(("browser", "navigate"))
    if "窗口" in query and not terms.intersection({"click", "press", "scroll", "drag"}):
        terms.update(("window", "state"))
    exact = set(re.findall(r"[a-z0-9_-]+", query))
    names = {name: _terms(name) for name in table}
    frequency = Counter(token for tokens in names.values() for token in tokens)
    scores = {}
    for name, tool in table.items():
        # Allow a keyword lookup, but not incidental prose in a longer task.
        overlap = terms & names[name]
        if preselect and len(terms) > 1 and not overlap and name not in recent:
            continue
        # A rare service or action should outrank generic terms such as "check".
        score = 50 * (name.casefold() in exact)
        score += sum(2 + 2 / frequency[token] for token in sorted(overlap))
        score += len(terms & _terms(tool.source + " " + tool.description))
        score += 2 * (name in recent)
        if score:
            scores[name] = score
    matches = sorted(scores, key=lambda n: (-scores[n], n))
    if preselect and len(matches) > 1 and scores[matches[0]] >= scores[matches[1]] + 3:
        return matches[:1]
    return matches


def _deferred(tool):
    return dict(tool.spec(), defer_loading=True)


def _wrap(session, specs):
    return namespace(specs) if session.responses_route == "chatgpt" else specs


def _search_mode(session, mode):
    route = session.responses_route
    model = session.cfg.get("model") or ""
    known = route in ("sdk", "chatgpt") and re.match(r"gpt-5\.[45]($|-)", model)
    # The subscription endpoint has also completed client-side search on Luna.
    known = known or (route == "chatgpt" and model == "gpt-6-luna")
    if route and model.startswith("gpt-") and (mode == "native" or (mode == "auto" and known)):
        return "native"
    return "portable"


def replay(session, history, table, mode):
    """Remove revoked or stale definitions on the wire, without editing the transcript."""
    if not any(
        i.get("type") == "tool_search_output" or i.get("name") == "search_tools" for i in history
    ):
        return history
    portable = set()
    native = mode == "native"
    result = []
    for item in history:
        kind = item.get("type")
        if kind == "tool_search_output":
            specs = [
                spec
                for spec in functions(item["tools"])
                if native and spec.get("name") in table and _deferred(table[spec["name"]]) == spec
            ]
            item = dict(item, tools=_wrap(session, specs))
        elif kind == "function_call" and item.get("name") == "search_tools":
            portable.add(item["call_id"])
        elif kind == "function_call_output" and item["call_id"] in portable:
            try:
                data = json.loads(item["output"])
                if isinstance(data, dict) and isinstance(data.get("matches"), list):
                    data["matches"] = [
                        n
                        for n in data["matches"]
                        if n in table and session.loaded_tools.get(n) is table[n]
                    ]
                    item = dict(item, output=dump(data))
            except (TypeError, ValueError):
                pass
        result.append(item)
    return result


def search_output(call, tools=()):
    return dict(
        type="tool_search_output",
        call_id=call["call_id"],
        execution="client",
        status="completed",
        tools=list(tools),
    )


class Selection:
    """The advertised and executable subset for one inference, never a permission grant."""

    def __init__(self, session, table, history=None):
        self.session = session
        self.table = table.copy()
        self.extra = []
        self.mode = "direct"
        config = session.cfg.get("context", {})
        mode = config.get("tool_search", "auto")
        deferred = {n: t for n, t in table.items() if t.source.startswith("mcp:")}
        if mode == "off" or session.review or not deferred:
            return
        limit = session.cfg.get("context_bytes", 12_000_000)
        history = session.history if history is None else history
        search_mode = _search_mode(session, mode)
        native = search_mode == "native"
        direct = None
        if mode != "auto" or "tool_search_threshold" in config:
            if len(deferred) < config.get("tool_search_threshold", 30):
                return
        elif not (native and any(i.get("type") == "tool_search_output" for i in history)):
            # Keep native results valid when the live catalogue shrinks.
            # Compare only the stable prefix. Growing chat history does not
            # by itself change which tools should be exposed.
            direct = self._cold_size()
            if len(deferred) < 30 and direct <= min(limit, 3 * (session.memory.window // 20)):
                return
        budget = min(1024, max(160, limit // 20))
        description = _directory(deferred, actions=mode == "auto", budget=budget)
        search = Tool("search_tools", description, schema(query=str), "read", self.portable)
        self.mode = search_mode
        if "search_tools" in table:
            raise Stop(2, "duplicate tool")
        self.deferred = deferred
        self.table = {n: t for n, t in table.items() if n not in deferred}
        recent = [i["name"] for i in history[-30:] if i.get("type") == "function_call"]
        query = session._memory_query
        if session.task:
            query += " " + str(session.task.get("goal", ""))
        count = config.get("tool_preselect", 3)
        if mode == "auto" and len(dump(history)) > 32_000:
            # A second round replays the whole history. Cover more recent matches.
            count = min(count * 2, 32)
        names = ranked(deferred, query, recent, preselect="tool_preselect" not in config)[:count]
        self.table.update({n: deferred[n] for n in names})
        if native:
            self.extra.append(
                dict(
                    type="tool_search",
                    execution="client",
                    description=search.description,
                    parameters=search.schema,
                )
            )
        else:
            for name, tool in session.loaded_tools.items():
                if deferred.get(name) is tool:
                    self.table[name] = tool
            self.table["search_tools"] = search
        # A single large preselected schema may leave nothing to defer.
        if direct is not None and self._cold_size() >= direct:
            self.mode = "direct"
            self.table = table.copy()
            self.extra = []
            return
        self.specs_table = self.table.copy()
        if native:
            for spec in discovered(replay(session, history, table, self.mode)):
                name = spec["name"]
                self.table[name] = table[name]
                self.specs_table.pop(name, None)

    def _cold_size(self):
        return len(dump(self.session.memory._payload(self.session.history[:1], self.specs())).encode())

    def specs(self):
        visible = getattr(self, "specs_table", self.table)
        return [visible[n].spec() for n in sorted(visible)] + self.extra

    def find(self, query):
        start = time.monotonic()
        live = self.session.visible_table()
        table = {n: t for n, t in self.deferred.items() if live.get(n) is t}
        names = ranked(table, query)[:8]
        self.session.emit(
            "tools.search", mode=self.mode, matches=len(names), duration=time.monotonic() - start
        )
        return names

    async def portable(self, query):
        names = self.find(query)
        loaded = self.session.loaded_tools
        for name in names:
            loaded.pop(name, None)
            loaded[name] = self.deferred[name]
        while len(loaded) > 24:
            loaded.pop(next(iter(loaded)))
        return dict(matches=names)

    def native(self, call):
        names = self.find(call["arguments"]["query"])
        specs = [_deferred(self.deferred[n]) for n in names]
        return search_output(call, _wrap(self.session, specs))
