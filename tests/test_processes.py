"""Run real children, with Seatbelt enabled separately on an opted-in Mac."""

import asyncio
import os
from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from yoke import runner, sandbox
from yoke.tools import ToolError


@pytest.fixture
def backend(monkeypatch):
    if os.getenv("YOKE_SHELL_TEST") != "1" or not sandbox.available():
        monkeypatch.setattr(sandbox, "argv", lambda root, temp, command: ["/bin/sh", "-c", command])


def handles(tools):
    by_name = {t.name: t.handler for t in tools}
    return [by_name["process_" + name] for name in ("start", "poll", "write", "stop")]


async def until(poll, pid, condition):
    async with asyncio.timeout(4):
        while True:
            data = await poll(pid)
            if condition(data):
                return data
            await asyncio.sleep(0.01)


async def test_background_io(tmp_path, backend):
    async with AsyncExitStack() as stack:
        tools = runner.process_tools(tmp_path, stack)
        start, poll, write, _ = handles(tools)
        pid = (await start('echo ready; read line; echo "$line"; echo problem >&2; exit 9'))[
            "process_id"
        ]
        ready = await until(poll, pid, lambda data: data["stdout"])
        assert ready["stdout"] == "ready\n" and ready["status"] == "running"
        assert not (await poll(pid))["stdout"]
        other = runner.process_tools(tmp_path, stack)
        with pytest.raises(ToolError):
            await handles(other)[1](pid)
        sent = await write(pid, "hello\n")
        assert sent["status"] == "running"
        result = await until(poll, pid, lambda data: data["status"] != "running")
        assert result["status"] == "exited" and result["exit_code"] == 9
        assert result["stdout"] == "hello\n" and result["stderr"] == "problem\n"
        with pytest.raises(ToolError):
            await poll(pid)


@pytest.mark.parametrize("method", ["stop", "close", "revoke", "timeout"])
async def test_termination(tmp_path, backend, method):
    async with AsyncExitStack() as stack:
        tools = runner.process_tools(tmp_path, stack, timeout=0.8 if method == "timeout" else 10)
        start, poll, _, stop = handles(tools)
        pid = (await start('echo "$HOME"; sleep 60 & echo $!; wait'))["process_id"]
        text = ""
        async with asyncio.timeout(4):
            while text.count("\n") < 2:
                text += (await poll(pid))["stdout"]
                await asyncio.sleep(0.01)
        folder, child = text.splitlines()
        if method == "stop":
            assert (await stop(pid))["status"] == "stopped"
        elif method == "timeout":
            result = await until(poll, pid, lambda data: data["status"] != "running")
            assert result["status"] == "timed_out"
        elif method == "revoke":
            await runner.stop_all(tools)
            with pytest.raises(ToolError):
                await poll(pid)
    assert not Path(folder).exists()
    for _ in range(50):
        try:
            os.kill(int(child), 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.01)
    pytest.fail("child survived")


async def test_venv_environment(tmp_path, backend):
    env = tmp_path / ".venv"
    (env / "bin").mkdir(parents=True)
    (env / "pyvenv.cfg").touch()
    (env / "bin/python").touch()
    result = await runner.run(tmp_path, 'echo "$VIRTUAL_ENV"; echo "$PATH"')
    venv, path = result["stdout"].splitlines()
    assert Path(venv) == env and path.startswith(f"{env}/bin:")


async def test_immediate_stop_and_partial_utf8(tmp_path, backend):
    async with AsyncExitStack() as stack:
        start, poll, write, stop = handles(runner.process_tools(tmp_path, stack))
        pid = (await start("sleep 60"))["process_id"]
        assert (await stop(pid))["status"] == "stopped"
        pid = (await start(r"printf '\344'; echo waiting >&2; read message; printf '\275\240'"))[
            "process_id"
        ]
        first = await until(poll, pid, lambda data: data["stderr"])
        assert not first["stdout"]
        await write(pid, "\n")
        result = await until(poll, pid, lambda data: data["stdout"])
        assert result["stdout"] == "你"
