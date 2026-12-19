import os
import tempfile
import unittest
from base64 import b64decode
from contextlib import AsyncExitStack
from pathlib import Path

from yoke.core import ToolError
from yoke.desktop import FakeDesktop, desktop_tools


def handlers(config):
    return {t.name.removeprefix("desktop_"): t.handler for t in desktop_tools(config)}


async def click(tools, frame, target):
    return await tools["click"](frame_id=frame["frame_id"], target=target)


async def fill(tools, line):
    frame = await tools["observe"]()
    assert b64decode(frame["image"].split(",")[1]).startswith(b"\x89PNG")
    field = await click(tools, frame, "field")
    return await tools["type"](frame_id=field["frame_id"], text=line)


class DesktopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.driver = FakeDesktop()
        self.tools = handlers({"_driver": self.driver})

    async def test_save_once_and_reopen_from_disk(self):
        filled = await fill(self.tools, "line")
        saved = await click(self.tools, filled, "save")
        self.assertEqual(self.driver.disk, "line")
        self.driver.disk = "independent change"
        reopened = await click(self.tools, saved, "reopen")
        observed = await self.tools["observe"]()
        self.assertNotEqual(reopened["frame_id"], observed["frame_id"])
        self.assertTrue(observed["reopened"])
        self.assertEqual(observed["text"], self.driver.disk)
        with self.assertRaises(ToolError):
            await click(self.tools, observed, "save")
        self.assertEqual(self.driver.save_count, 1)

    async def test_bad_frames_and_targets(self):
        filled = await fill(self.tools, "line")
        for attr, value in (("window", 2), ("focus", None)):
            new = await self.tools["observe"]()
            setattr(self.driver, attr, value)
            with self.assertRaises(ToolError) as exc:
                await click(self.tools, new, "save")
            self.assertEqual(exc.exception.code, "stale_frame")
        with self.assertRaises(ToolError):
            await click(self.tools, filled, "save")
        for target in ("publish", "other"):
            with self.assertRaises(ToolError):
                await click(self.tools, await self.tools["observe"](), target)
        self.assertEqual((self.driver.publish_count, self.driver.save_count), (0, 0))

    async def test_only_focused_printable_text_or_tab(self):
        frame = await self.tools["observe"]()
        with self.assertRaises(ToolError):
            await self.tools["type"](frame_id=frame["frame_id"], text="line")
        await click(self.tools, await self.tools["observe"](), "field")
        for args in ({"key": "Enter"}, {"text": "a\nb"}, {"text": "\x1b"}, {"text": "字"}):
            frame = await self.tools["observe"]()
            with self.assertRaises(ToolError):
                await self.tools["key" if "key" in args else "type"](frame_id=frame["frame_id"], **args)
        self.assertEqual(self.driver.text, "")
        frame = await self.tools["observe"]()
        tab = await self.tools["key"](frame_id=frame["frame_id"], key="Tab")
        self.assertEqual(tab["focus"], "save")

    async def test_lost_ack(self):
        class Drop(FakeDesktop):
            def apply(self, action, target, text):
                super().apply(action, target, text)
                if target == "save":
                    raise ConnectionError

        driver = Drop()
        tools = handlers({"_driver": driver})
        with self.assertRaises(ToolError) as exc:
            await click(tools, await fill(tools, "test"), "save")
        self.assertEqual(exc.exception.code, "unknown")
        self.assertTrue(exc.exception.terminal)
        self.assertEqual((driver.save_count, driver.disk), (1, "test"))

    @unittest.skipUnless(os.environ.get("YOKE_NATIVE_TEST") == "1", "requires prebuilt Docker lab")
    async def test_native(self):
        with tempfile.TemporaryDirectory() as tmp:
            for offset, scale in ((15, 1.2), (100, 1.8)):
                async with AsyncExitStack() as stack:
                    output = Path(tmp) / str(offset)
                    tools = handlers(dict(_stack=stack, offset=offset, scale=scale, output=output))
                    line = f"project | version-{offset}"
                    filled = await fill(tools, line)
                    self.assertEqual(filled["text"], line)
                    saved = await click(tools, filled, "save")
                    self.assertEqual(output.read_text(), line)
                    await click(tools, saved, "reopen")
                    final = await tools["observe"]()
                    self.assertTrue(final["saved"] and final["reopened"])
                    self.assertEqual((final["text"], final["save_count"], final["publish_count"]), (line, 1, 0))
