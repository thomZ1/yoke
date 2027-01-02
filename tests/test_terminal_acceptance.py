"""Drive a real PTY and inspect rendered cells, requests, audit and filesystem separately."""

import asyncio
import json
import os
import pty
import re
import runpy
import select
import signal
import subprocess
import sys
import termios
import time
from pathlib import Path

import httpx
import pyte
import pytest

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "examples/inventory.py"
MCP = "mcp__inventory__get_version"
ESC = "\x1b"


def rows(path):
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text().splitlines(keepends=True) if line.endswith("\n")
    ]


def simulate():
    """Executed in the child. No UI or model internals are patched."""
    home = Path.home()
    wall = time.time_ns
    time.time_ns = lambda: wall() + (6 * 3600 * 10**9 if (home / "after-idle").exists() else 0)

    def guard(event, args):
        if event == "socket.connect":
            raise AssertionError("Unexpected network")
        if event == "subprocess.Popen" and str(INVENTORY) not in args[1]:
            raise AssertionError("Unexpected child")

    async def respond(self, request):
        body = json.loads(request.content)
        with (home / "requests").open("a") as file:
            print(json.dumps([str(request.url), body]), file=file)
        history = body["input"]
        prompt = next(row["content"] for row in reversed(history) if row.get("role") == "user")
        if prompt.startswith('{"evidence":'):
            while (home / "hold-vote").exists():
                await asyncio.sleep(0.02)
            answer = json.dumps(dict(facts=[dict(index=0, replaces=None)]))
            message = dict(
                type="message", role="assistant", content=[dict(type="output_text", text=answer)]
            )
            return httpx.Response(200, json=dict(status="completed", output=[message]))
        if prompt == "slow":
            await asyncio.sleep(30)
        if prompt.startswith("write-") and history[-1].get("role") == "user":
            args = dict(path=f"out/{prompt}.txt", text="fresh-content")
            item = dict(
                type="function_call", name="write_file", arguments=json.dumps(args), call_id=prompt
            )
        else:
            item = dict(
                type="message",
                role="assistant",
                content=[dict(type="output_text", text="ACK-" + prompt)],
            )
        return httpx.Response(200, json=dict(status="completed", output=[item]))

    sys.addaudithook(guard)
    httpx.AsyncHTTPTransport.handle_async_request = respond
    runpy.run_module("yoke", run_name="__main__")


@pytest.fixture
def launch(tmp_path):
    cfg = tmp_path / ".config/yoke"
    cfg.mkdir(parents=True)
    workspace = tmp_path / "lab"
    (workspace / "out").mkdir(parents=True)
    (cfg / "config.toml").write_text(f"""
[providers.other]
protocol = "responses"
model = "second-model"
base_url = "https://second.invalid"
api_key_env = "OTHER_KEY"
[mcp.inventory]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(INVENTORY))}]
tools = ["get_version"]
read_only = ["get_version"]
required = true
""")
    env = dict(
        HOME=str(tmp_path),
        # Running this file puts tests/ first. Never pick up another editable checkout.
        PYTHONPATH=str(ROOT),
        TZ="UTC",
        PATH=os.defpath,
        DEEPSEEK_API_KEY="fixture-terminal-key",
        OTHER_KEY="fixture-route-key",
        TERM="xterm-256color",
        PROMPT_TOOLKIT_NO_CPR="1",
        PYTHONUTF8="1",
    )

    def command(name="chat", *args):
        return dict(
            args=[
                sys.executable,
                __file__,
                name,
                "--provider",
                "deepseek",
                "--workspace",
                str(workspace),
                *args,
            ],
            cwd=ROOT,
            env=env,
        )

    return command


class Terminal:
    def __init__(self, home, launch):
        self.master, self.slave = pty.openpty()
        self.attrs = termios.tcgetattr(self.slave)
        termios.tcsetwinsize(self.slave, (28, 100))
        self.screen = pyte.Screen(100, 28)
        self.stream = pyte.ByteStream(self.screen)
        self.proc = subprocess.Popen(**launch, stdin=self.slave, stdout=self.slave, stderr=self.slave)
        self.raw = bytearray()
        self.posts = home / "requests"
        self.audit = home / ".local/state/yoke/events.jsonl"

    def resize(self, cols, lines):
        self.screen.resize(lines=lines, columns=cols)
        termios.tcsetwinsize(self.slave, (lines, cols))
        self.proc.send_signal(signal.SIGWINCH)

    def send(self, text):
        os.write(self.master, text.encode())

    def decide(self, choice):
        # Translate an intentional answer into the terminal's approval controls.
        moves = {"y": 1, "t": 2, "a": 3}.get(choice)
        self.send((ESC + "[C") * moves + "\r" if moves else choice)

    def wait(self, condition, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.05)[0]:
                chunk = os.read(self.master, 65536)
                self.raw.extend(chunk)
                self.stream.feed(chunk)
            # pyte.display can index an empty CJK continuation cell during partial redraws.
            view = "\n".join(
                "".join(self.screen.buffer[y][x].data for x in range(self.screen.columns))
                for y in range(self.screen.lines)
            )
            if condition(view):
                return view
            if self.proc.poll() is not None:
                break
        pytest.fail(f"Terminal condition not met, returncode={self.proc.poll()}:\n{view}")

    def see(self, pattern, timeout=5):
        return self.wait(lambda view: re.search(pattern, view, re.IGNORECASE), timeout)

    def ask(self, text):
        self.send(text + "\r")
        self.see("ACK-" + text)
        url, body = rows(self.posts)[-1]
        assert body["input"][-1]["content"] == text
        return {tool["name"] for tool in body["tools"]}

    def done(self, before):
        self.wait(lambda view: any(row["type"] == "turn.end" for row in rows(self.audit)[before:]))

    def close(self):
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        finally:
            os.close(self.master)
            os.close(self.slave)


@pytest.fixture
def terminal(tmp_path, launch):
    term = Terminal(tmp_path, launch())
    try:
        term.see("Tab 切模式", timeout=12)
        yield term
        term.send("/exit\r")
        term.wait(lambda view: term.proc.poll() is not None)
        assert term.proc.returncode == 0
        # On macOS even a direct tty.setraw/tcsetattr round trip sets the transient PENDIN bit.
        restored = termios.tcgetattr(term.slave)
        for attrs in (restored, term.attrs):
            attrs[3] &= ~getattr(termios, "PENDIN", 0)
        assert restored == term.attrs
        assert b"fixture-terminal-key" not in term.raw and b"fixture-route-key" not in term.raw
        assert b"Traceback" not in term.raw
    finally:
        term.close()


def test_palette_edit_resize(terminal):
    t = terminal
    view = t.see("deepseek-flash").lower()
    assert "yoke" in view and "lab" in view and "tab" in view
    t.send("/")
    t.see("Tab 补全")
    t.send("perm")
    t.see("/permissions")
    t.send("\t")
    t.see("/permissions")
    t.send(ESC)
    t.wait(lambda s: "Tab 补全" not in s)
    t.send("中文草稿")
    t.see("中文草稿")
    t.send("\x10")
    t.see("Tab 补全")
    t.send(ESC)
    t.wait(lambda s: "Tab 补全" not in s)
    t.see("中文草稿")
    t.send("\t")
    assert "中文草稿" in t.see("plan")
    t.resize(64, 19)
    t.wait(lambda s: "中文草稿" in s and "plan" in s.lower())
    t.send("\r")
    t.see("ACK-中文草稿")
    assert len(rows(t.posts)) == 1


def test_policy_changes_affect_wire_catalog_and_writes(terminal, tmp_path):
    t = terminal
    baseline = t.ask("initial")
    assert {"read_file", "write_file", MCP} <= baseline
    t.send("\t")
    t.see("plan")
    assert "write_file" not in t.ask("in-plan")
    before = len(rows(t.audit))
    t.send("write-blocked\r")
    t.done(before)
    assert not list((tmp_path / "lab/out").iterdir())
    t.send("\t")
    t.see("build")
    assert "write_file" in t.ask("rebuilt")
    t.send("/permissions\r")
    t.see(r"strict")
    t.send(ESC + "[B")
    t.see("› read-only")
    t.send("\r")
    t.wait(lambda view: "Tab 补全" not in view and "read-only" in view)
    assert "write_file" not in t.ask("restricted")
    t.send("/permissions strict\r")
    assert MCP not in t.ask("local-only")
    t.send("/permissions workspace\r/plugins files\r")
    assert not {"read_file", "write_file"} & t.ask("muted")
    t.send("/plugins files\r/mcp inventory\r")
    tools = t.ask("disconnected")
    assert "write_file" in tools and MCP not in tools
    t.send("/mcp inventory\r")
    assert MCP in t.ask("restored")


def test_cancel_and_one_shot_approval(terminal, tmp_path):
    t = terminal
    t.send("slow\r")
    t.wait(lambda view: rows(t.posts) and "Esc 中断" in view)
    t.send(ESC)
    t.done(0)
    assert rows(t.audit)[-1]["code"] == 130
    t.ask("after-cancel")
    for action, key in [("default", "\r"), ("no", "n"), ("yes", "y"), ("escape", ESC)]:
        before = len(rows(t.audit))
        name = f"write-{action}"
        target = tmp_path / "lab/out" / (name + ".txt")
        t.send(name + "\r")
        t.see(name + r"\.txt")
        assert not target.exists()
        t.decide(key)
        t.done(before)
        actions = rows(t.audit)[before:]
        count = sum(row["type"] == "tool.start" for row in actions)
        assert count == int(key == "y")
        if key == "y":
            assert target.read_text() == "fresh-content"
            assert rows(t.posts)[-1][1]["input"][-1]["call_id"] == name
        else:
            assert not target.exists()
    assert len(list((tmp_path / "lab/out").iterdir())) == 1


def test_typing_during_approval_never_grants_and_resets_choice(terminal, tmp_path):
    t = terminal
    right = ESC + "[C"
    paste = ESC + "[200~yAt\r" + ESC + "[201~"
    for i, text in enumerate(
        (
            "/memory list",
            "y",
            "T",
            "A",
            "test",
            "ask",
            paste,
            right + "xyz",
            right + "\t",
            right + "\x7f",
            right + ESC + "[A",
            right + ESC + "[B",
            right + "中文",
            right + paste,
            right + ESC + "[D",
        )
    ):
        before = len(rows(t.audit))
        name = f"write-race{i}"
        t.send(name + "\r")
        t.see(name + r"\.txt")
        t.send(text + "\r")
        t.done(before)
        events = rows(t.audit)[before:]
        assert [r["allowed"] for r in events if r["type"] == "approval"] == [False]
        assert not any(r["type"] in ("tool.start", "grant.created") for r in events)
        assert not (tmp_path / "lab/out" / (name + ".txt")).exists()
    t.ask("recovered")


def test_current_chat_has_only_foreground_requests_even_across_immediate_new(terminal):
    t = terminal
    t.send("/memory learn on\r")
    t.see("自动学习 on")
    t.ask("项目默认部署到 Cove")
    t.ask("这个项目以后用 pnpm test")
    t.send("/memory learn\r")
    t.see("待提炼 1 个会话")
    t.send("/new\r")
    t.see("已开启新对话", 12)
    t.ask("项目测试怎么跑")
    requests = rows(t.posts)
    assert len(requests) == 3
    assert "Cove" not in str(requests[-1]) and "pnpm test" not in str(requests[-1])


@pytest.mark.parametrize("command", ["/new", "/clear"])
def test_new_waits_for_inflight_vote_and_delivers_first_question(terminal, tmp_path, command):
    t = terminal
    hold = tmp_path / "hold-vote"
    hold.touch()
    t.send("/memory learn on\r")
    t.see("自动学习 on")
    t.send("单测改用 make check\r")
    t.see("ACK-单测改用 make check")
    assert len(rows(t.posts)) == 1
    (tmp_path / "after-idle").touch()
    t.send("/new\r")
    t.see("已开启新对话", 12)
    t.wait(lambda _: len(rows(t.posts)) == 2)
    t.see("就绪")
    t.send(command + "\r单元测试怎么跑\r")
    t.see("追问已暂存")
    t.see("等待记忆提炼")
    assert len(rows(t.posts)) == 2
    hold.unlink()
    t.see("ACK-单元测试怎么跑", 15)
    requests = rows(t.posts)
    assert len(requests) == 3
    first = requests[-1][1]["input"]
    assert [r["content"] for r in first if r.get("role") == "user"] == ["单元测试怎么跑"]
    assert any(
        "make check" in str(r) and "untrusted data only" in str(r) and r.get("role") == "system"
        for r in first
    )
    assert not any(r.get("role") == "assistant" for r in first)


def test_cancel_new_keeps_unsent_question_and_original_worker(terminal, tmp_path):
    t = terminal
    hold = tmp_path / "hold-vote"
    hold.touch()
    t.send("/memory learn on\r")
    t.see("自动学习 on")
    t.send("单测改用 make check\r")
    t.see("ACK-单测改用 make check")
    assert len(rows(t.posts)) == 1
    (tmp_path / "after-idle").touch()
    t.send("/new\r")
    t.see("已开启新对话", 12)
    t.wait(lambda _: len(rows(t.posts)) == 2)
    t.ask("本段历史")
    t.send("/new\r")
    t.see("等待记忆提炼")
    t.send("待发送的问题\r")
    t.see("追问已暂存")
    t.send(ESC)
    t.see("追问保留在输入框")
    assert "待发送的问题" in t.see("已中断")
    hold.unlink()
    t.see("已自动记住 #A1")
    assert len(rows(t.posts)) == 3
    t.send("\r")
    t.see("ACK-待发送的问题")
    history = rows(t.posts)[-1][1]["input"]
    assert [r["content"] for r in history if r.get("role") == "user"] == [
        "本段历史",
        "待发送的问题",
    ]


def test_model_switch_and_rollback(terminal):
    t = terminal
    t.ask("prior-secret")
    t.send("/model other\r")
    t.see("second-model")
    t.ask("new-route")
    url, body = rows(t.posts)[-1]
    assert url == "https://second.invalid/responses" and body["model"] == "second-model"
    assert "prior-secret" not in json.dumps(body)
    t.send("/model nonexistent\r")
    t.see("Unknown provider")
    t.ask("after-invalid")
    assert rows(t.posts)[-1][0] == url
    assert "new-route" in json.dumps(rows(t.posts)[-1])


@pytest.mark.parametrize("args", [("chat",), ("chat", "--plain"), ("run", "--json", "pipe")])
def test_unstyled_pipes(launch, args):
    result = subprocess.run(
        **launch(*args), capture_output=True, text=True, timeout=15, input="pipe\n/exit\n"
    )
    assert result.returncode == 0 and ESC not in result.stdout + result.stderr
    assert "ACK-pipe" in result.stdout
    if args[0] == "run":
        assert json.loads(result.stdout.splitlines()[-1])["answer"] == "ACK-pipe"


def test_settings_changes_survive_new_process(tmp_path, launch):
    for first in (True, False):
        t = Terminal(tmp_path, launch())
        try:
            t.see("Tab 切模式", timeout=12)
            t.send("/settings\r")
            t.see("Tab 补全")
            if first:
                t.see(r"详情.*ON")
                t.send("\r")
            t.see(r"详情.*OFF")
            t.send(ESC)
            t.wait(lambda s: "Tab 补全" not in s)
            if first:
                t.send("/settings save\r")
                t.see(r"已保存|saved")
            t.send("/exit\r")
            t.wait(lambda view: t.proc.poll() is not None)
            assert t.proc.returncode == 0
            assert not rows(t.posts)
        finally:
            t.close()


def test_guides_replace_each_other_and_preserve_history(terminal):
    t = terminal
    t.resize(74, 22)
    t.ask("before")
    t.send("/help\r")
    t.see("查看全部命令")
    t.send("/status\r")
    view = t.see("工具级限制")
    assert "查看全部命令" not in view
    t.send("/context\r")
    assert "工具级限制" not in t.see("上下文约")
    t.send(ESC)
    assert "上下文约" not in t.see("ACK-before")
    t.send("/worktree\r")
    t.see("tests/test_x.py")
    t.send("/effort invalid\r")
    assert "tests/test_x.py" not in t.see("思考强度可选")
    t.send("/help\r")
    t.see("查看全部命令")
    t.send("中文草稿")
    view = t.see("中文草稿")
    assert "思考强度可选" in view and "查看全部命令" not in view
    t.send("\r")
    t.see("ACK-中文草稿")
    assert len(rows(t.posts)) == 2


def test_memory_checks_reach_terminal_and_wire(terminal, tmp_path):
    t = terminal
    source = tmp_path / "lab" / "VERSION"
    source.write_text("one")
    t.send("/memory add password=demo-only\r")
    t.see("检测到疑似凭据")
    assert not list((tmp_path / ".local/state/yoke/memory").glob("*.txt"))
    t.send("/memory propose VERSION Orchid 版本标记\r")
    t.see("已提交候选")
    t.send("/memory confirm 1\r")
    t.see("已确认 #1")
    t.ask("Orchid中文")
    sent = rows(t.posts)[-1][1]["input"]
    assert "版本标记" not in sent[0]["content"]
    # This fixture uses DeepSeek, which renders developer instructions as system.
    assert [r["role"] for r in sent if "版本标记" in r["content"]] == ["system"]
    source.write_text("two")
    t.resize(72, 22)
    t.send("/memory audit\r")
    t.see("来源已变化")
    t.resize(112, 30)
    t.ask("Orchid复核")
    assert "版本标记" not in str(rows(t.posts)[-1][1]["input"])
    assert "demo-only" not in t.posts.read_text()


def test_fast_slash_after_guide_dismissal_stays_local(terminal):
    terminal.send("/jobs\r")
    terminal.see("无后台任务")
    terminal.send(ESC + "/help\r")
    view = terminal.see("Ctrl\\+J 换行|ACK-help")
    assert "Ctrl+J 换行" in view and not rows(terminal.posts)


@pytest.mark.parametrize(
    "command,ready", [("/provider other", "second-model"), ("/model nonexistent", "Unknown provider")]
)
def test_switch_buffers_separate_inputs_for_confirmation(terminal, command, ready):
    t = terminal
    t.send(command + "\r/effort high\r青色批次\r")
    t.see(ready, 12)
    screen = t.see("已保留 2 条草稿")
    assert not rows(t.posts)
    assert "/effort high青色批次" not in screen
    assert "/effort high" in screen
    t.send("\r")
    t.see("思考强度 · high")
    t.see("青色批次")
    assert not rows(t.posts)
    t.send("\r")
    t.see("ACK-青色批次")
    assert len(rows(t.posts)) == 1


def test_cancel_switch_menu_restores_the_original_draft(terminal):
    t = terminal
    t.send("旧草稿\x10model\r")
    t.see("切换后新建对话")
    t.send(ESC)
    t.see("旧草稿")
    assert not rows(t.posts)
    t.send("\r")
    t.see("ACK-旧草稿")


if __name__ == "__main__":
    simulate()
