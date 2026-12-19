"""DraftPad has no external target, and its process starts only after approval."""

import asyncio
import base64
import os
import secrets
import sys
from contextlib import AsyncExitStack
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from yoke.cocoa import AppKitLab, cocoa_tools
from yoke.tools import Stop, ToolError, dispatch

live = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("YOKE_COCOA_TEST") != "1",
    reason="opens a dedicated native macOS DraftPad window",
)


async def test_deny_does_not_spawn(tmp_path, monkeypatch):
    spawn = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with AsyncExitStack() as stack:
        path = tmp_path / "draft.txt"
        tools = cocoa_tools(stack, path)
        assert [tool.effect for tool in tools] == ["screen", "input", "input"]
        assert all(tool.name.startswith("computer_pad_") for tool in tools)
        observe, click, _ = tools
        session = SimpleNamespace(
            emit=Mock(),
            tick=lambda: 0,
            unresolved=set(),
            verifier=None,
            approve=AsyncMock(return_value=False),
            history=[],
            pending={},
        )
        call = dict(name=observe.name, call_id="one", arguments="{}")
        with pytest.raises(Stop) as blocked:
            await dispatch(session, call, {observe.name: observe}, False)
        assert blocked.value.code == 3
        with pytest.raises(ToolError, match="Observe"):
            await click.handler(target="save", frame_id="invented")
        assert str(path.resolve()) in click.prepare(target="save")
        assert "publish" not in click.schema["properties"]["target"]["enum"]
        spawn.assert_not_awaited()
        assert not path.exists()


def test_draft_output_paths(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    path = folder / "draft"
    driver = AppKitLab(path, False)
    folder.rename(tmp_path / "old")
    folder.mkdir()
    with pytest.raises(ToolError, match="changed"):
        driver.check_path()
    path.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError):
        AppKitLab(path, False)
    path.unlink()
    path.write_text("unrelated")
    with pytest.raises(ValueError):
        AppKitLab(path, False)
    assert path.read_text() == "unrelated"


@live
@pytest.mark.parametrize("images", [False, True])
async def test_native_window(tmp_path, images):
    from PIL import Image

    path = tmp_path / "draft.txt"
    text = "Yoke 你好 " + secrets.token_hex(4)
    async with AsyncExitStack() as stack:
        observe, click, enter = cocoa_tools(stack, path, images=images)
        view = await observe.handler()
        assert view["window"] > 0 and not view["saved"] and not view["focus"]
        with pytest.raises(ToolError) as refused:
            await enter.handler(frame_id=view["frame_id"], text=text)
        assert refused.value.code == "denied"
        with pytest.raises(ToolError) as stale:
            await click.handler(frame_id=view["frame_id"], target="field")
        assert stale.value.code == "stale_frame"
        view = await observe.handler()
        focused = await click.handler(frame_id=view["frame_id"], target="field")
        assert focused["focus"] == "field"
        typed = await enter.handler(frame_id=focused["frame_id"], text=text)
        assert typed["text"] == text and not path.exists()
        if images:
            assert typed["image"] != focused["image"]
            png = base64.b64decode(typed["image"].split(",", 1)[1])
            with Image.open(BytesIO(png)) as image:
                assert image.format == "PNG" and image.width >= 580
        else:
            assert "image" not in typed
        saved = await click.handler(frame_id=typed["frame_id"], target="save")
        assert saved["saved"] and saved["save_count"] == 1
        assert path.read_text() == text and path.stat().st_mode & 0o077 == 0
        reopened = await click.handler(frame_id=saved["frame_id"], target="reopen")
        assert reopened["reopened"] and reopened["text"] == text and not reopened["publish_count"]
        with pytest.raises(ToolError):
            await click.handler(frame_id=reopened["frame_id"], target="save")
        final = await observe.handler()
        assert final["save_count"] == 1 and final["publish_count"] == 0
    assert path.read_text() == text


@live
async def test_replaced_file_never_read_and_worker_exits(tmp_path):
    path = tmp_path / "draft.txt"
    driver = AppKitLab(path, False)
    try:
        frame = await driver.exchange("observe")
        focus = await driver.exchange("click", target="field", frame_id=frame["frame_id"])
        typed = await driver.exchange("type", text="test", frame_id=focus["frame_id"])
        saved = await driver.exchange("click", target="save", frame_id=typed["frame_id"])
        path.rename(tmp_path / "original.txt")
        path.write_text("test")
        with pytest.raises(ToolError, match="Inspect"):
            await driver.exchange("click", target="reopen", frame_id=saved["frame_id"])
    finally:
        await driver.close()
    assert driver.process.returncode is not None
