import json
import os
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path

from yoke.core import ToolError
from yoke.mcp_bridge import mcp_tools

# Independent wire peer. No SDK automatic pagination, routing or error handling.
PEER = """
import json, os, sys
initialized = changed = False
def tool(name):
    return {"name": name, "inputSchema": {"type": "object"}}
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "notifications/initialized":
        initialized = True
        continue
    reply = {"id": request["id"], "jsonrpc": "2.0"}
    params = request.get("params", {})
    if method == "initialize":
        result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                  "serverInfo": {"name": "test", "version": "1"}}
    elif method == "tools/list":
        assert initialized
        if params.get("cursor") == "page2":
            result = {"tools": [tool("private" if changed else "get.version"), tool("keep")]}
        else:
            result = {"tools": [tool("a.b"), tool("a_b"),
                                {"name":"bad", "inputSchema":{"type":"array"}}],
                      "nextCursor":"page2"}
    elif method == "tools/call":
        assert initialized
        assert params["name"] in ("get.version", "keep")
        arg = params["arguments"]["project"]
        if arg == "disconnect":
            break
        if arg == "change":
            changed = True
            print(json.dumps({"jsonrpc":"2.0","method":"notifications/tools/list_changed"}))
        if arg == "rpc":
            reply["error"] = {"code":-32603, "message":"SECRET"}
        result = {"content":[{"type":"text", "text":v} for v in [arg, sys.argv[1]]],
                  "structuredContent":{"pid":os.getpid()}, "isError":arg == "error"}
    if "error" not in reply:
        reply["result"] = result
    print(json.dumps(reply), flush=True)
"""


def peer(version):
    return dict(command=sys.executable, args=["-c", PEER, version],
                tools=["get.version", "keep", "a.b", "a_b", "bad"], read_only=["get.version"])


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_pagination_routing_and_exit(self):
        warnings = []
        pids = []
        async with AsyncExitStack() as stack:
            tools = await mcp_tools({"alpha": peer("one"), "beta": peer("two")}, stack, warnings.append)
            self.assertTrue(any("collision" in w for w in warnings))
            self.assertTrue(any("schema" in w for w in warnings))
            index = {t.name: t for t in tools}
            self.assertEqual(len(tools), 4)
            for name, expected in (("alpha", "one"), ("beta", "two")):
                tool = index[f"mcp__{name}__get_version"]
                self.assertEqual(tool.effect, "read")
                result = await tool.handler(project="Orchid")
                self.assertEqual([b["text"] for b in result["content"]], ["Orchid", expected])
                pids.append(result["structuredContent"]["pid"])
        self.assertNotEqual(*pids)
        for pid in pids:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    async def test_changes_and_errors(self):
        async with AsyncExitStack() as stack:
            tools = await mcp_tools({"a": peer("v")}, stack, lambda _: None)
            old, other = tools
            for arg, code in [("error", "mcp_tool_error"), ("rpc", "mcp_rpc")]:
                with self.assertRaises(ToolError) as caught:
                    await old.handler(project=arg)
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("SECRET", str(caught.exception))
            await old.handler(project="change")
            with self.assertRaises(ToolError) as caught:
                await old.handler(project="Orchid")
            self.assertEqual(caught.exception.code, "mcp_stale")
            await tools.refresh()
            self.assertEqual([t.name for t in tools], [other.name])
            self.assertEqual(tools[0].effect, "unknown")
            with self.assertRaises(ToolError) as caught:
                await tools[0].handler(project="disconnect")
            self.assertEqual(caught.exception.code, "mcp_disconnected")
            self.assertTrue(caught.exception.terminal)

    async def test_startup(self):
        config = dict(command=sys.executable, args=["-c", "import sys; sys.stdin.read()"],
                      tools=["x"], startup_seconds=0.2)
        warnings = []
        async with AsyncExitStack() as stack:
            self.assertEqual(await mcp_tools({"slow": config}, stack, warnings.append), [])
            self.assertIn("TimeoutError", warnings[0])
            with self.assertRaises(ValueError):
                await mcp_tools({"bad": dict(config, required=True, command="relative")}, stack, self.fail)

            with self.assertRaisesRegex(ValueError, "no usable tools"):
                await mcp_tools({"missing": dict(peer("v"), tools=["absent"], required=True)},
                                stack, self.fail)

    async def test_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "calls"
            script = Path(__file__).resolve().parents[1] / "examples" / "inventory.py"
            config = dict(command=sys.executable, args=[str(script), "--log", str(log)],
                          tools=["get_version"], read_only=["get_version"])
            async with AsyncExitStack() as stack:
                tool, = await mcp_tools({"inventory": config}, stack, self.fail)
                result = await tool.handler(project="Orchid")
                self.assertEqual(result["structuredContent"], {"project": "Orchid", "version": "1.4.2"})
            self.assertEqual(json.loads(log.read_text()), ["get_version", {"project": "Orchid"}])
