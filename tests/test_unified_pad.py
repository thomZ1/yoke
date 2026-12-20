"""Opt-in macOS tests through the production tool dispatcher and paired YokeControl."""

import base64
import json
import os
import secrets
import sys
import time
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from yoke.mac_native import native_tools
from yoke.tools import Stop, dispatch

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("YOKE_COCOA_TEST") != "1",
    reason="requires YokeControl and an isolated macOS DraftPad window",
)


def field(frame):
    (control,) = (item for item in frame["controls"] if item.get("fill"))
    return control


def action(frame, button="", *, text=""):
    ref = field(frame)["ref"]
    if button:
        (ref,) = (c["ref"] for c in frame["controls"] if c.get("press") and button in c["label"])
    return dict(
        frame_id=frame["frame_id"],
        action="press" if button else "fill",
        ref=ref,
        text=text,
        x=0,
        y=0,
        end_x=0,
        end_y=0,
    )


def jpeg(frame):
    with Image.open(BytesIO(base64.b64decode(frame["image"].split(",", 1)[1]))) as image:
        assert image.format == "JPEG"
        image.load()
        return image.tobytes()


@pytest.mark.parametrize(
    "visual,replace",
    [(False, False), (True, False), (False, True)],
    ids=["ax", "ax-and-screenshot", "replaced-file"],
)
async def test_draftpad(tmp_path, visual, replace):
    from tests.draftpad import draftpad

    path = tmp_path / "draft.txt"
    marker = "你好 " + secrets.token_hex(6)
    session = SimpleNamespace(
        cfg={},
        unresolved=set(),
        verifier=None,
        pending={},
        history=[],
        uncertain=set(),
        emit=Mock(),
        tick=time.monotonic,
        approve=AsyncMock(),
    )

    async def call(name, *, approve=True, error=None, **args):
        session.approve.return_value = approve
        request = dict(name=name, call_id=secrets.token_hex(6), arguments=json.dumps(args))
        await dispatch(session, request, tools, False)
        result = session.history[-1]["output"]
        if isinstance(result, list):
            data = json.loads(result[0]["text"])
            data["image"] = result[1]["image_url"]
        else:
            data = json.loads(result)
        assert data.get("error") == error, data.get("message")
        return data

    with draftpad(tmp_path) as app:
        cfg = dict(enabled=True, native=True, apps=[str(app)])
        tools = {t.name: t for t in native_tools(cfg, vision=visual)}
        windows = await call("computer_windows", app=app.stem)
        (window,) = windows["windows"]
        target = dict(app=app.stem, window_id=window["window_id"])

        async def observe(image=False):
            view = await call("computer_window_observe", **target, visual=image)
            assert view["pid"] == windows["pid"] and view["window_id"] == target["window_id"]
            assert ("image" in view) == image
            return view

        initial = await observe()
        with pytest.raises(Stop, match="denied"):
            await call("computer_window_act", approve=False, **action(initial, text=marker))
        # AX actions use fresh structural references. A visual frame can change
        # due to an insertion caret or a focus animation while awaiting approval.
        if visual:
            pixels = jpeg(await observe(image=True))
        else:
            with pytest.raises(Stop, match="denied"):
                await observe(image=True)
        before = await observe()
        assert marker not in field(before)["label"] and not path.exists()
        edit = action(before, text=marker)
        await call("computer_window_act", **edit)
        await call("computer_window_act", error="stale_frame", **edit)
        if visual:
            assert pixels != jpeg(await observe(image=True))
        filled = await observe()
        assert marker in field(filled)["label"] and not path.exists()

        await call("computer_window_act", **action(filled, "Save draft"))
        assert path.read_text() == marker and path.stat().st_mode & 0o077 == 0
        saved = await observe()
        assert any("Saved" in c["label"] for c in saved["controls"])
        await call("computer_window_act", **action(saved, text="unsaved"))
        changed = await observe()
        assert "unsaved" in field(changed)["label"] and path.read_text() == marker
        if replace:
            path.rename(tmp_path / "original.txt")
            replacement = secrets.token_hex(12)
            path.write_text(replacement)
        await call("computer_window_act", **action(changed, "Reopen"))
        final = await observe()
        status = "Rejected" if replace else "Reopened"
        assert any(status in c["label"] for c in final["controls"])
        if replace:
            assert replacement not in str(final) and path.read_text() == replacement
            assert (tmp_path / "original.txt").read_text() == marker
        else:
            assert marker in field(final)["label"] and path.read_text() == marker

    with pytest.raises(ProcessLookupError):
        os.kill(windows["pid"], 0)
