"""No CLI arguments. Simulate only HTTP, exercise actual PTY + stdio MCP."""

import json
import os
import runpy
import sys
from pathlib import Path

import httpx
import pytest
from test_terminal_acceptance import ESC, INVENTORY, MCP, ROOT, Terminal, rows

MODEL = "gpt-6.1-terra"
QUERY = "魔兽世界 国服 无限"
URL = "https://example.org/check-42"
ACTIONS = {
    "load": ("load_skill", {"name": "local-check"}),
    "rpc-no": (MCP, {"project": "Orchid"}),
    "rpc-yes": (MCP, {"project": "Orchid"}),
    **{key: ("web_search", {"query": QUERY, "limit": 2}) for key in ("deny", "find", "ro", "strict")},
}


def simulate():
    home = Path.home()

    def guard(event, args):
        if event == "socket.connect":
            raise AssertionError("Unexpected network")
        if event == "subprocess.Popen":
            with (home / "children").open("a") as f:
                print(json.dumps(args[1]), file=f)
            if str(INVENTORY) not in args[1]:
                raise AssertionError("Unexpected child")

    async def respond(self, request):
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "models": [
                        dict(slug="decoy", visibility="list"),
                        dict(slug=MODEL, visibility="list"),
                    ]
                },
            )
        body = json.loads(request.content)
        with (home / "requests").open("a") as f:
            print(json.dumps(body), file=f)
        last = body["input"][-1]
        if body["tools"][0]["type"] == "web_search":
            item = dict(
                type="web_search_call",
                status="completed",
                action=dict(type="search", queries=[QUERY]),
                results=[dict(url=URL, title="Result 42", snippet="Search marker")],
            )
        elif last.get("role") == "user" and last["content"] in ACTIONS:
            key = last["content"]
            name, args = ACTIONS[key]
            item = dict(
                type="function_call",
                namespace="yoke",
                name=name,
                call_id=key,
                arguments=json.dumps(args),
            )
        else:
            label = last.get("call_id") or last["content"]
            item = dict(
                type="message", role="assistant", content=[dict(type="output_text", text="ACK-" + label)]
            )
        event = dict(type="response.completed", response=dict(status="completed", output=[item]))
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")

    sys.addaudithook(guard)
    httpx.AsyncHTTPTransport.handle_async_request = respond
    runpy.run_module("yoke", run_name="__main__")


@pytest.fixture
def default_tty(tmp_path, request):
    home = tmp_path
    auth = home / ".config/yoke/chatgpt"
    auth.mkdir(mode=0o700, parents=True)
    token = auth / "auth.json"
    token.touch(mode=0o600)
    user = dict(
        client_id="test",
        subject="test",
        id_token="id",
        access_token="dummy-key",
        refresh_token="dummy-refresh",
        expires_at=4102444800,
        scopes=["chatgpt.tokens.use.direct"],
    )
    token.write_text(json.dumps(dict(host="test", active="1", accounts={"1": user})))
    for root, name in [(".agents", "local-check"), (".codex", "second-check")]:
        folder = home / root / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Local acceptance check\n---\n"
            + "用户指令" * 800
            + "\nCHECK-752\n"
        )
    rpc = [str(INVENTORY), "--log", str(home / "rpc")]
    (home / ".codex/config.toml").write_text(f"""
model = "{MODEL}"
[mcp_servers.inventory]
command = {json.dumps(sys.executable)}
args = {json.dumps(rpc)}
[mcp_servers.disabled]
enabled = false
command = {json.dumps(sys.executable)}
args = {json.dumps(rpc + ["--version", "DISABLED"])}
""")
    if getattr(request, "param", "") == "opt-out":
        (home / ".config/yoke/config.toml").write_text("[imports.codex]\nenabled = false\n")
        cfg = home / ".codex/config.toml"
        cfg.write_text('web_search = "disabled"\n' + cfg.read_text())
    workspace = home / "lab"
    workspace.mkdir()
    env = dict(
        HOME=str(home),
        PYTHONPATH=str(ROOT),
        TERM="xterm-256color",
        PATH=os.defpath,
        TZ="UTC",
        PROMPT_TOOLKIT_NO_CPR="1",
        PYTHONUTF8="1",
    )
    t = Terminal(home, dict(args=[sys.executable, __file__], env=env, cwd=workspace))
    try:
        t.see("就绪", timeout=15)
        t.see(MODEL)
        yield t
        t.send("/exit\r")
        t.wait(lambda _: t.proc.poll() is not None)
        assert t.proc.returncode == 0
        assert b"dummy-key" not in t.raw and b"dummy-refresh" not in t.raw
        assert not any("DISABLED" in cmd for cmd in rows(home / "children"))
    finally:
        t.close()


def native_background(t):
    for line in t.screen.buffer.values():
        for cell in line.values():
            assert cell.bg == "default" and not cell.reverse


def tools(request):
    return {item["name"] for item in request["tools"][0]["tools"]}


def decide(t, answer, before):
    t.decide(answer)
    t.done(before)
    t.wait(lambda view: "请求权限" not in view)
    assert [r["allowed"] for r in rows(t.audit)[before:] if r["type"] == "approval"] == [answer == "y"]


def test_default_skill_and_mcp(default_tty, tmp_path):
    t = default_tty
    native_background(t)
    t.send("/skills\r")
    t.wait(lambda view: "local-check" in view and "second-check" in view)
    t.send(ESC)
    t.wait(lambda view: "Tab 补全" not in view)
    t.send("/mcp\r")
    t.see("inventory")
    native_background(t)
    t.send(ESC)
    t.wait(lambda view: "Tab 补全" not in view)
    t.send("load\r")
    t.see("ACK-load")
    first, second = rows(t.posts)
    assert first["model"] == MODEL and MCP in tools(first)
    assert not any(name.startswith("mcp__disabled") for name in tools(first))
    instructions = first["input"][0]
    assert instructions["role"] == "developer" and "You are Yoke" in instructions["content"]
    assert all(name in instructions["content"] for name in ("local-check", "second-check"))
    # A registry version is a local fact even when public web search is available.
    assert "web_search" in tools(first)
    assert "workspace or private registry facts" in instructions["content"]
    assert "public releases or explicit web lookups" in instructions["content"]
    assert "CHECK-752" not in json.dumps(first)
    assert "CHECK-752" in second["input"][-1]["output"]

    rpc = tmp_path / "rpc"
    for key, answer in [("rpc-no", "n"), ("rpc-yes", "y")]:
        before = len(rows(t.audit))
        t.send(key + "\r")
        t.wait(lambda view: "请求权限" in view and "Orchid" in view)
        assert not rpc.exists()
        decide(t, answer, before)
        if answer == "n":
            assert not rpc.exists()
    assert rows(rpc) == [["get_version", {"project": "Orchid"}]]
    assert "1.4.2" in rows(t.posts)[-1]["input"][-1]["output"]


def test_plan_web_approval_and_restricted_modes(default_tty):
    t = default_tty
    t.send("\t")
    t.see("Plan")
    for key, answer in [("deny", "\r"), ("find", "y")]:
        before = len(rows(t.audit))
        t.send(key + "\r")
        t.wait(lambda view: "请求权限" in view and QUERY in view)
        native_background(t)
        catalog = tools(rows(t.posts)[-1])
        assert "web_search" in catalog and "write_file" not in catalog and MCP not in catalog
        assert all(body["tools"][0]["type"] != "web_search" for body in rows(t.posts))
        decide(t, answer, before)
        if key == "deny":
            assert not any(row["type"] == "tool.start" for row in rows(t.audit)[before:])
    t.see("ACK-find")
    native_background(t)
    web, followup = rows(t.posts)[-2:]
    assert web["tools"][0]["type"] == "web_search"
    assert QUERY in web["input"][-1]["content"]
    assert URL in followup["input"][-1]["output"]
    for sandbox, prompt in [("read-only", "ro"), ("strict", "strict")]:
        before = len(rows(t.audit))
        t.send(f"/permissions {sandbox}\r{prompt}\r")
        t.done(before)
        assert "web_search" not in tools(rows(t.posts)[-1])
        assert not any(row["type"] == "tool.start" for row in rows(t.audit)[before:])
    assert sum(body["tools"][0]["type"] == "web_search" for body in rows(t.posts)) == 1


@pytest.mark.parametrize("default_tty", ["opt-out"], indirect=True)
def test_explicit_opt_out(default_tty, tmp_path):
    t = default_tty
    t.send("catalog\r")
    t.see("ACK-catalog")
    (body,) = rows(t.posts)
    assert not {MCP, "web_search", "web_fetch"} & tools(body)
    assert "local-check" not in json.dumps(body) and "second-check" not in json.dumps(body)
    assert not rows(tmp_path / "children")


if __name__ == "__main__":
    simulate()
