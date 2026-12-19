"""Exercise real process management with a test-only argv builder, independent of Seatbelt."""

import asyncio
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from yoke import runner


@pytest.fixture(autouse=True)
def shell(monkeypatch):
    monkeypatch.setattr(runner.sandbox, "argv", lambda root, temp, command: ["/bin/sh", "-c", command])


async def test_scratch_environment_and_exit_code(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_FROM_HOST", "secret")
    output = await runner.run(
        tmp_path, 'pwd; echo "$HOME"; echo "$TMPDIR"; cat; echo "$SECRET_FROM_HOST" >&2; exit 3'
    )
    cwd, home, temp = output["stdout"].splitlines()
    assert Path(cwd) == tmp_path.resolve()
    assert home == temp and not Path(home).exists()
    assert output["stderr"] == "\n"
    assert output["exit_code"] == 3 and not output["truncated"]


async def test_overflow_binary_output(tmp_path):
    script = "import os; os.write(1,b'\\x00'*500000); os.write(2,b'\\xff'*500000)"
    output = await runner.run(tmp_path, f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}")
    assert output["exit_code"] == 0 and output["truncated"]
    assert output["stdout"] and output["stderr"]
    assert len(json.dumps(output, ensure_ascii=False).encode()) < 8192


@pytest.mark.parametrize("cancel", [True, False])
async def test_cleanup_group(tmp_path, cancel):
    pidfile = tmp_path / "pid"
    task = asyncio.create_task(runner.run(tmp_path, "sleep 60 & echo $! > pid; wait", timeout=0.6))
    for _ in range(40):
        if pidfile.exists() and pidfile.read_text():
            break
        await asyncio.sleep(0.01)
    pid = int(pidfile.read_text())
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await asyncio.wait_for(task, 2)
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.01)
    pytest.fail("child survived process group cleanup")
