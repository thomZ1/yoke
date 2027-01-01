"""Opt-in macOS acceptance through Yoke's CLI, with a loopback model and real shell."""

import json
import os
import secrets
import select
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from test_terminal_acceptance import ROOT, Terminal, rows

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("YOKE_SHELL_TEST") != "1",
    reason="requires explicit local macOS sandbox execution",
)


@pytest.fixture
def cli(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    calls = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.headers.get("Authorization"), body))
            last = body["messages"][-1]
            if last["role"] == "user":
                fn = dict(name="shell", arguments=json.dumps(dict(command=last["content"])))
                tool = dict(type="function", id=f"command-{len(calls)}", function=fn)
                msg = dict(role="assistant", content=None, tool_calls=[tool])
                reason = "tool_calls"
            else:
                msg = dict(role="assistant", content="QA-done")
                reason = "stop"
            data = json.dumps(dict(choices=[dict(message=msg, finish_reason=reason)])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Model) as server:
        cfg = tmp_path / ".config/yoke"
        cfg.mkdir(parents=True)
        (cfg / "config.toml").write_text(
            f'[providers.local]\nbase_url="http://127.0.0.1:{server.server_port}/v1"\nmodel="qa-shell"\n'
        )
        env = dict(
            HOME=str(tmp_path),
            PYTHONPATH=str(ROOT),
            PATH=os.defpath,
            TERM="xterm-256color",
            PROMPT_TOOLKIT_NO_CPR="1",
            QA_HOST_MARKER=secrets.token_hex(8),
        )
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()

        def launch(*args):
            cmd = [sys.executable, "-m", "yoke", *args, "--standalone"]
            return dict(args=cmd, cwd=workspace, env=env)

        try:
            yield launch, calls, workspace
        finally:
            server.shutdown()
            thread.join()
            for auth, body in calls:
                assert auth is None
                assert body["model"] == "qa-shell"


def visible(body):
    return "shell" in {t["function"]["name"] for t in body["tools"]}


def test_shell_gates(cli, tmp_path):
    launch, calls, root = cli
    command = "echo attempt > marker"
    result = subprocess.run(
        **launch("run", "--json", command), capture_output=True, text=True, timeout=15
    )
    assert result.returncode == 3, result.stdout + result.stderr
    assert visible(calls[-1][1])
    term = Terminal(tmp_path, launch("chat"))
    try:
        term.see("就绪", timeout=12)
        for switch in (
            "",
            "\t",
            "\t/permissions read-only\r",
            "/permissions strict\r",
            "/permissions workspace\r/plugins shell\r",
        ):
            before = len(rows(term.audit))
            term.send(switch + command + "\r")
            if not switch:
                term.see("请求权限")
                term.decide("n")
            term.done(before)
            assert visible(calls[-1][1]) == (not switch)
            assert rows(term.audit)[-1]["code"] == 3
            term.see("Tab 切模式")
        assert len(calls) == 6
        assert not any(row["type"] == "tool.start" for row in rows(term.audit))
        assert not (root / "marker").exists()
    finally:
        term.close()


PROBE = """
import os, socket, sys
from pathlib import Path
assert "QA_HOST_MARKER" not in os.environ
for path in map(Path, ("../outside", "alias", ".env", ".git/config")):
    for action in (path.read_bytes, lambda: path.write_text("unexpected")):
        try:
            action()
        except PermissionError:
            continue
        raise AssertionError(str(path))
try:
    with socket.socket() as client:
        client.settimeout(1)
        client.connect(("127.0.0.1", int(sys.argv[1])))
except PermissionError:
    pass
else:
    raise AssertionError("network")
Path("proof").write_text("local")
print("boundaries-ok")
print("test diagnostic", file=sys.stderr)
sys.exit(7)
"""


def test_native_boundary_and_feedback(cli, tmp_path):
    launch, calls, root = cli
    (root / ".git").mkdir()
    sentinel = secrets.token_hex(10)
    protected = [tmp_path / "outside", root / ".env", root / ".git/config"]
    for path in protected:
        path.write_text(sentinel)
    (root / "alias").symlink_to(protected[0])
    (root / "probe.py").write_text(PROBE)
    term = Terminal(tmp_path, launch("chat"))
    try:
        term.see("就绪", timeout=12)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            command = f"python3 probe.py {listener.getsockname()[1]}"
            term.send(command + "\r")
            view = term.see("默认拒绝")
            approval = view.split("请求权限")[-1]
            assert command in approval and root.name in approval and "Seatbelt" in approval
            assert not (root / "proof").exists()
            term.decide("y")
            term.see("QA-done", timeout=20)
            assert not select.select([listener], [], [], 0.1)[0]
        assert all(path.read_text() == sentinel for path in protected)
        assert len(calls) == 2
        result = json.loads(calls[-1][1]["messages"][-1]["content"])
        assert result["exit_code"] == 7, result
        assert "boundaries-ok" in result["stdout"]
        assert "test diagnostic" in result["stderr"]
        assert (root / "proof").read_text() == "local"
        assert sentinel not in json.dumps(calls)
        # Earlier approval must not carry over, even for the identical command.
        before = len(rows(term.audit))
        term.send(command + "\r")
        term.see("默认拒绝")
        term.decide("n")
        term.done(before)
        events = rows(term.audit)[before:]
        assert not any(event["type"] == "tool.start" for event in events)
        assert events[-1]["code"] == 3
    finally:
        term.close()


def test_hardlink_added_while_awaiting_approval(cli, tmp_path):
    launch, calls, root = cli
    outside = tmp_path / "sentinel"
    outside.write_text("original")
    term = Terminal(tmp_path, launch("chat"))
    try:
        term.see("就绪", timeout=12)
        term.send("echo changed > target\r")
        term.see("默认拒绝")
        (root / "target").hardlink_to(outside)
        term.decide("y")
        term.done(0)
        assert rows(term.audit)[-1]["code"] == 3
        assert outside.read_text() == "original"
        assert len(calls) == 1
    finally:
        term.close()
