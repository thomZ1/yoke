"""Cold request budgets and discovery from the policy-filtered catalogue."""

from datetime import UTC
from unittest.mock import AsyncMock, Mock

import pytest

from yoke.core import Session, Tool, schema


def tool(server, action, size=0):
    return Tool(
        f"mcp__{server}__{action}",
        action + "x" * size,
        schema(),
        "read",
        AsyncMock(),
        source="mcp:" + server,
    )


def session(external, **context):
    cfg = dict(zone=UTC, workspace=".", model="gpt-6.3-astra", context=context)
    return Session(cfg, AsyncMock(), [], None, Mock(), None, external=external)


def test_cost_gate_and_user_overrides():
    # Same number of tools, very different schemas. No chat history in the gate.
    small = [tool("desk", f"action_{i}") for i in range(12)]
    large = [tool("desk", f"action_{i}", 1800) for i in range(12)]
    s = session(small)
    s.history.append(dict(role="user", content="x" * 25000))
    assert s.memory.prepare().selection.mode == "direct"
    s.external = large
    view = s.memory.prepare()
    assert view.selection.mode == "portable" and view.size < 30000
    assert view.specs == s.request_specs()
    assert session(large, tool_search="off").memory.prepare().selection.mode == "direct"
    assert session(large, tool_search_threshold=13).memory.prepare().selection.mode == "direct"
    assert session(small, tool_search_threshold=10).memory.prepare().selection.mode == "portable"


def test_small_window_avoids_larger_search_envelope():
    s = session([tool("a", "tiny")], window_tokens=1024)
    assert s.memory.prepare().selection.mode == "direct"
    s.external.append(tool("b", "huge", 2000))
    assert s.memory.prepare().selection.mode == "portable"


@pytest.mark.parametrize(
    "query,target",
    [
        ("帮我截一张网页截图", "browser_take_screenshot"),
        ("browser screenshot", "browser_take_screenshot"),
        ("打开网页", "browser_navigate"),
        ("用浏览器打开 https://example.org", "browser_navigate"),
        ("给当前页面截个图", "browser_take_screenshot"),
        ("帮我点一下桌面窗口里的按钮", "click"),
        ("查看当前窗口", "get_window_state"),
        ("mcp__computer-use__click", "click"),
    ],
)
def test_discovery_and_preselection_share_aliases(query, target):
    external = [
        tool("playwright", n, 4500)
        for n in ("browser_take_screenshot", "browser_click", "browser_snapshot", "browser_navigate")
    ]
    external += [tool("computer-use", n, 4500) for n in ("get_window_state", "click", "list_windows")]
    s = session(external)
    s._memory_query = query
    view = s.memory.prepare()
    names = [spec["name"] for spec in view.specs if spec["name"].startswith("mcp__")]
    assert len(names) == 1 and names[0].endswith("__" + target)
    assert view.selection.find(query)[0] == names[0]
    s.policy.disabled_mcp.add("computer-use")
    assert not any("computer-use" in n for n in view.selection.find(query))
    assert "computer-use" not in str(s.memory.prepare().specs)


def test_directory_is_bounded_and_exposes_only_permitted_capabilities():
    s = session([tool(f"s{i}", "lookup", 530) for i in range(150)] + [tool("private", "secret")])
    s.policy.disabled_mcp.add("private")
    desc = next(t["description"] for t in s.request_specs() if t["name"] == "search_tools")
    assert "private" not in desc and "secret" not in desc
    assert len(desc.encode()) <= 1024


def test_weak_description_matches_remain_searchable_without_automatic_preselection():
    external = [tool("node_repl", "js"), tool("browser", "snapshot")]
    external[0].description = "Run the code and return a summary. " * 620
    s = session(external)
    s._memory_query = "run the tests and give me a summary"
    view = s.memory.prepare()
    assert not any(t["name"].startswith("mcp__") for t in view.specs)
    assert view.selection.find("summary") == ["mcp__node_repl__js"]
    s._memory_query = "用本地 shell 执行脚本"
    assert not any(t["name"].startswith("mcp__") for t in s.request_specs())


def test_exact_search_omits_shared_terms_but_keeps_collisions_and_multiple_targets():
    s = session(
        [tool("a", "get_item"), tool("b", "get_item"), tool("b", "get_other")], tool_search_threshold=1
    )
    selection = s.memory.prepare().selection
    assert selection.find("mcp__a__get_item") == ["mcp__a__get_item"]
    assert selection.find("get_item") == ["mcp__a__get_item", "mcp__b__get_item"]
    assert selection.find("mcp__b__get_other, mcp__a__get_item") == [
        "mcp__a__get_item",
        "mcp__b__get_other",
    ]
    assert selection.find("get_other") == ["mcp__b__get_other"]
    assert len(selection.find("get")) == 3
    s.policy.disabled_mcp.add("a")
    assert selection.find("mcp__a__get_item") == []
    assert selection.find("get_item") == ["mcp__b__get_item"]


def test_tight_byte_limit_and_single_tool_preselected():
    s = session([tool("desk", f"action_{i}", 1000) for i in range(10)])
    s.cfg["context_bytes"] = 8000
    assert s.memory.prepare().selection.mode == "portable"
    assert s.memory.prepare().size < 8000
    s = session([tool("big", "lookup", 21000)])
    assert s.memory.prepare().selection.mode == "portable"
    s._memory_query = "mcp__big__lookup"
    auto = s.memory.prepare()
    s.cfg["context"]["tool_search"] = "off"
    assert auto.payload == s.memory.prepare().payload


def test_preselection_never_replaces_native_result_and_revocation_scrubs_it():
    s = session([tool("big", "lookup", 21000)])
    s.responses_route = "sdk"
    s.cfg["model"] = "gpt-5.4"
    lookup = dict(
        type="tool_search_call", call_id="find", arguments={"query": "lookup"}, execution="client"
    )
    searched = s.memory.prepare().selection.native(lookup)
    s.history.extend([lookup, searched])
    s._memory_query = "mcp__big__lookup"
    current = s.memory.prepare()
    assert current.selection.mode == "native"
    assert current.history[-1]["tools"] == searched["tools"] and searched["tools"]
    assert not any(t.get("name") == "mcp__big__lookup" for t in current.specs)
    # Dropping below the search threshold must not invalidate a live result.
    s.memory.window = 500000
    assert s.memory.prepare().history[-1]["tools"] == searched["tools"]
    s.policy.disabled_mcp.add("big")
    assert s.memory.prepare().history[-1]["tools"] == []
    assert searched["tools"]
