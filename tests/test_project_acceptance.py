"""Standalone PTY project checks against real macOS processes and a loopback model."""

import asyncio
import json
import os
import subprocess
import sys
import time
from contextlib import AsyncExitStack

import pytest
from test_shell_acceptance import cli as cli
from test_terminal_acceptance import Terminal, rows

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("YOKE_SHELL_TEST") != "1",
    reason="requires explicit local macOS sandbox execution",
)


@pytest.fixture
def project(cli, tmp_path):  # noqa: F811 - imported pytest fixture
    launch, calls, root = cli
    t = Terminal(tmp_path, launch("chat"))
    try:
        t.see("就绪", 15)

        def ask(command, decision=None):
            before = len(rows(t.audit))
            t.send(command + "\r")
            if decision:
                t.see("默认拒绝", 8)
                t.decide(decision)
            t.wait(lambda v: any(e["type"] == "turn.end" for e in rows(t.audit)[before:]), 26)
            t.see("Tab 切模式")
            end = rows(t.audit)[-1]
            if decision == "n":
                assert end["code"] == 3
                return
            assert end["code"] == 0, end
            result = json.loads(calls[-1][1]["messages"][-1]["content"])
            assert result["ok"], result
            return result

        yield root, ask, t
    finally:
        t.close()


def test_shell_text_and_paste_cannot_create_reusable_grants(project):
    root, ask, term = project
    command = "echo marked >> counter"
    right = "\x1b[C"
    for text in ("test", "ask", "/memory list", right * 2 + "t", right * 3 + "\x1b[200~A\r\x1b[201~"):
        before = len(rows(term.audit))
        term.send(command + "\r")
        term.see("默认拒绝")
        term.send(text + "\r")
        term.done(before)
        events = rows(term.audit)[before:]
        assert [r["allowed"] for r in events if r["type"] == "approval"] == [False]
        assert not any(r["type"] in ("grant.created", "tool.start") for r in events)
        assert not (root / "counter").exists()
    assert ask(command, "t")["exit_code"] == 0
    ask(command, "n")  # The previous turn ended its task grant.
    assert (root / "counter").read_text() == "marked\n"
    assert [r["duration_scope"] for r in rows(term.audit) if r["type"] == "grant.created"] == ["task"]


def test_exact_grant_and_timeout(project):
    root, ask, term = project
    cmd = "echo ran >> calls"
    assert ask(cmd, "a")["exit_code"] == 0
    assert ask(cmd)["exit_code"] == 0
    ask(cmd + "; echo accidental > other", "n")
    term.send("\t")
    term.see("模式 · Plan")
    term.send("\t")
    term.see("模式 · Build")
    ask(cmd, "n")
    assert (root / "calls").read_text() == "ran\nran\n"
    assert not (root / "other").exists()
    started = time.monotonic()
    out = ask("sleep 16; echo finished; exit 9", "y")
    assert time.monotonic() - started >= 16
    assert out["exit_code"] == 9 and out["stdout"].strip() == "finished"


@pytest.mark.parametrize("linked", [False, True])
def test_project_git_and_python(project, tmp_path, linked):
    root, ask, _ = project
    src = tmp_path / "source" if linked else root
    src.mkdir(exist_ok=True)

    def git(*args):
        subprocess.run(
            ["git", *args],
            cwd=src,
            check=True,
            capture_output=True,
            env=dict(HOME=str(tmp_path), PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1"),
        )

    git("init")
    (src / "greet.py").write_text("print(101)\n")
    git("add", "greet.py")
    git("-c", "user.name=QA", "-c", "user.email=qa@example.invalid", "commit", "-m", "Project marker")
    if linked:
        git("worktree", "add", "--detach", str(root), "HEAD")
    (root / "greet.py").write_text("print(102)\n")
    for cmd, marker in (
        ("git status", "greet.py"),
        ("git log", "Project marker"),
        ("git diff", "+print(102)"),
    ):
        result = ask(cmd)
        assert result["exit_code"] == 0 and marker in result["stdout"], result
    ask("git status; echo unexpected > other", "n")
    assert not (root / "other").exists()
    git_marker = root / ".git" if linked else root / ".git/config"
    original = git_marker.read_bytes()
    path = git_marker.relative_to(root)
    assert ask(f"echo changed > {path}", "y")["exit_code"] != 0
    assert git_marker.read_bytes() == original
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", ".venv"], cwd=root, check=True)
    env = root / ".venv/pyvenv.cfg"
    original = env.read_bytes()
    probe = ask("python -c 'import sys; print(sys.prefix)'", "y")
    assert probe["stdout"].strip() == str(root.resolve() / ".venv"), probe
    assert ask("echo changed > .venv/pyvenv.cfg", "y")["exit_code"] != 0
    assert env.read_bytes() == original


async def test_real_job_lifetime(tmp_path):
    from yoke.runner import process_tools
    from yoke.tools import ToolError

    def handles(stack):
        return {t.name: t.handler for t in process_tools(tmp_path, stack)}

    async def expect_gone(pid):
        async with asyncio.timeout(4):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return
                await asyncio.sleep(0.04)

    async with AsyncExitStack() as owner, AsyncExitStack() as other:
        jobs = handles(owner)
        start, poll, write, stop = (
            jobs[f"process_{action}"] for action in ("start", "poll", "write", "stop")
        )
        key = (await start('echo ready; read msg; echo "got-$msg"; exit 6'))["process_id"]
        with pytest.raises(ToolError):
            await handles(other)["process_poll"](key)
        async with asyncio.timeout(4):
            while not (item := await poll(key))["stdout"]:
                await asyncio.sleep(0.04)
        assert item["stdout"] == "ready\n"
        assert not (await poll(key))["stdout"]
        item = await write(key, "probe\n")
        text = item["stdout"]
        async with asyncio.timeout(4):
            while item["status"] == "running":
                await asyncio.sleep(0.04)
                item = await poll(key)
                text += item["stdout"]
        assert text == "got-probe\n" and item["exit_code"] == 6
        for label in ("stop", "close"):
            key = (await start(f"echo $$ > {label}; exec sleep 30"))["process_id"]
            marker = tmp_path / label
            async with asyncio.timeout(4):
                while not marker.exists() or not marker.read_text():
                    await asyncio.sleep(0.04)
            pid = int(marker.read_text())
            if label == "stop":
                await stop(key)
                await expect_gone(pid)
    await expect_gone(pid)
