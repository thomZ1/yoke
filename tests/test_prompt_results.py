"""Request overlays and bounded, revocable readback."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.commands import execute
from yoke.config import _validate
from yoke.core import Session
from yoke.project import Project
from yoke.tools import Tool, ToolError, dump, schema


def create(tmp_path, **opts):
    cfg = dict(zone=ZoneInfo("UTC"), workspace=tmp_path, provider="sdk", model="gpt-5.4", context=opts)
    cfg["_project"] = Project(cfg)
    model = AsyncMock(return_value=[])
    model.responses_route = "sdk"
    tool = Tool("mcp__lab__quartz", "Quartz test", schema(), "read", AsyncMock(), source="mcp:lab")
    return Session(cfg, model, [], None, Mock(), AsyncMock(), external=[tool])


async def test_preview_equals_send(tmp_path):
    f = tmp_path / "AGENTS.md"
    f.write_text("FIRST")
    s = create(tmp_path)
    await s.begin("inspect")
    f.write_text("SECOND")
    preview = s.memory.prepare()
    await s.memory.request(preview.specs)
    sent = s.model.await_args.args[0]
    assert ("SECOND" in str(preview.history)) == ("SECOND" in str(sent))


async def test_result_scope_after_catalog_change_during_inference(tmp_path):
    import json
    from types import SimpleNamespace

    from yoke.mcp_bridge import _Catalog

    s = create(tmp_path, result_readback=True)
    tool = s.external[0]
    s.external = _Catalog(Mock())
    server = SimpleNamespace(name="lab", generation=1, loaded=1, timeout=2, tools=[tool])

    async def reload():
        server.tools = []
        server.loaded = server.generation

    server.reload = reload
    s.external.servers.append(server)
    await s.catalog()
    ref = s.results.preview(tool, dict(ok=True, text="x" * 6000 + "PRIVATE_SUFFIX"))
    assert "PRIVATE_SUFFIX" not in str(ref)

    async def model(rows, specs):
        if server.generation == 1:
            server.generation = 2
            args = dict(result_id=ref["result_id"], offset=6000, length=14)
            return [
                dict(type="function_call", name="read_result", call_id="r1", arguments=json.dumps(args))
            ]
        return [dict(type="message", role="assistant", content=[dict(type="output_text", text="ok")])]

    s.model.side_effect = model
    await s.turn("read remaining result")
    assert not s.external
    assert "PRIVATE_SUFFIX" not in str(s.model.await_args.args[0])


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.mark.parametrize(
    "setting",
    [
        dict(tool_search="bad"),
        dict(tool_search_threshold=True),
        dict(tool_preselect=33),
        dict(semantic_compact=True, native_compact_threshold=5000),
        dict(result_preview_bytes=10),
        dict(result_readback="no"),
        dict(native_compact_threshold=-1),
    ],
)
def test_invalid_context(setting):
    with pytest.raises(ValueError):
        _validate(dict(context=setting))


async def test_recall_is_transient_and_prefix_stable(tmp_path):
    s = create(tmp_path)
    s.project.change(["propose", "team", "Orchid REMEMBER_42"])
    s.project.change(["confirm", "1"])
    await s.begin("Orchid")
    before = s.memory.prepare().history
    assert "REMEMBER_42" not in dump(s.history)
    assert "REMEMBER_42" in before[1]["content"]
    s.history.append(dict(role="assistant", content="answered"))
    await s.begin("继续")
    assert s.memory.prepare().history[: len(before)] == before
    old_selection = s._selection.ids
    s.project.change(["forget", "1"])
    view = s.memory.prepare()
    assert "REMEMBER_42" not in dump(view.history)
    assert s._selection.ids == old_selection
    assert all(b["source"] != "experience" for b in s.memory.stats()["blocks"])
    assert "REMEMBER_42" not in dump(s.history)


async def test_real_workspace_readback_and_expiry(tmp_path):
    from yoke.local import local_tools

    s = create(tmp_path, result_readback=True, result_preview_bytes=1024)
    text = "甲乙\n" * 5000 + "证据-END"
    (tmp_path / "sample").write_text(text)
    tool = local_tools(tmp_path, None, readback=True)[0]
    s.tools.append(tool)
    data = await tool.handler(path="sample")
    ref = s.results.preview(tool, dict(data, ok=True))
    assert len(dump(ref).encode()) <= 1024 and "证据-END" not in dump(ref)
    key = ref["result_id"]
    end = await s.results.read(key, ref["tail_offset"], 512)
    assert end["text"] == text[-512:] and end["eof"]
    for offset, length in ((-1, 1), (len(text), 1), (0, 2049), (0, 0)):
        with pytest.raises(ToolError, match="offset"):
            await s.results.read(key, offset, length)
    other = create(tmp_path, result_readback=True)
    with pytest.raises(ToolError, match="expired"):
        await other.results.read(key, 0, 1)
    s.policy.revoke()
    with pytest.raises(ToolError, match="expired"):
        await s.results.read(key, 0, 1)
    s.tick = lambda: 0
    ref = s.results.preview(tool, data)
    s.tick = lambda: 901
    with pytest.raises(ToolError, match="expired"):
        await s.results.read(ref["result_id"], 0, 1)


async def test_no_preview_without_read_access(tmp_path):
    s = create(tmp_path, result_readback=True)
    tool = s.external[0]
    data = dict(text="body" * 2000)
    for extras in (dict(truncated=True), dict(image="image")):
        assert s.results.preview(tool, dict(data, **extras)) == dict(data, **extras)
    await execute(SimpleNamespace(session=s, note=Mock()), "/permissions strict")
    assert s.policy.sandbox == "strict"
    assert "read_result" not in s.visible_table()
    assert s.results.preview(tool, data) == data
    assert not s.results.records


@pytest.mark.parametrize("setting", ["plugins", "mcp"])
async def test_bad_toggle_preserves_readback_until_a_real_change(tmp_path, setting):
    s = create(tmp_path, result_readback=True)
    ui = SimpleNamespace(session=s, note=Mock())
    ref = s.results.preview(s.external[0], dict(text="x" * 6000 + "END"))
    key = ref["result_id"]
    with pytest.raises(ValueError):
        await execute(ui, f"/{setting} unknown")
    assert (await s.results.read(key, 6000, 3))["text"] == "END"
    await execute(ui, "/mcp lab")
    with pytest.raises(ToolError, match="expired"):
        await s.results.read(key, 6000, 3)
