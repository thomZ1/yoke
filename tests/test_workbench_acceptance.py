"""Black-box PTY acceptance. Real HTTP and stdio, synthetic credentials and isolated HOME."""

import json
import os
import secrets
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from test_terminal_acceptance import ROOT, Terminal, rows

MCP = "mcp__probe__echo"


@pytest.fixture
def gateway(tmp_path):
    calls = []
    key = secrets.token_hex(16)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != "/a/models" or self.headers.get("Authorization") != "Bearer " + key:
                self.send_error(404)
                return
            self.respond(dict(data=[dict(id="remote-alpha")]))

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            auth = self.headers.get("Authorization")
            calls.append((self.path, auth, body))
            if self.path == "/a/responses":
                last = body["input"][-1]
                if body["tools"] and body["tools"][0].get("name") == "probe":
                    if last.get("role") == "user":
                        item = dict(type="function_call", name="probe", call_id="check", arguments="{}")
                    else:
                        code = json.loads(last["output"])["code"]
                        item = dict(
                            type="message",
                            role="assistant",
                            content=[dict(type="output_text", text=code)],
                        )
                elif last.get("role") == "user" and last["content"].startswith("probe-"):
                    item = dict(type="function_call", name=MCP, call_id=last["content"], arguments="{}")
                else:
                    item = dict(
                        type="message", role="assistant", content=[dict(type="output_text", text="ACK")]
                    )
                reply = dict(status="completed", output=[item])
            elif self.path == "/b/chat/completions":
                msg = dict(role="assistant", content="ACK")
                reply = dict(choices=[dict(message=msg, finish_reason="stop")])
            else:
                self.send_error(404)
                return
            self.respond(reply)

        def respond(self, reply):
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    workspace = tmp_path / "work"
    workspace.mkdir()
    cfg = tmp_path / ".config/yoke/config.toml"
    cfg.parent.mkdir(parents=True, mode=0o700)
    env = dict(
        HOME=str(tmp_path),
        PYTHONPATH=str(ROOT),
        PATH=os.defpath,
        TZ="UTC",
        TERM="xterm-256color",
        PROMPT_TOOLKIT_NO_CPR="1",
        QA_TOKEN=key,
    )

    @contextmanager
    def launch(*args):
        t = Terminal(tmp_path, dict(args=[sys.executable, "-m", "yoke", *args], cwd=workspace, env=env))
        try:
            t.resize(140, 30)
            t.see("就绪", 12)
            yield t
            t.send("/exit\r")
            t.wait(lambda _: t.proc.poll() is not None, 8)
            assert t.proc.returncode == 0 and key.encode() not in t.raw
            assert key not in t.audit.read_text()
            assert all(key not in p.read_text() for p in cfg.parent.rglob("*.json"))
        finally:
            t.close()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        cfg.write_text(f'''standalone = true
provider = "alpha"
[providers.alpha]
model = "alpha-one"
api_key_env = "QA_TOKEN"
protocol = "responses"
base_url = "{base}/a"
[providers.beta]
model = "beta-one"
models = ["beta-two"]
protocol = "chat_completions"
base_url = "{base}/b"
''')
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield launch, cfg, calls
        finally:
            server.shutdown()
            thread.join()
            for path, auth, body in calls:
                assert auth == ("Bearer " + key if path == "/a/responses" else None)
                assert key not in json.dumps(body)


def turn(t, prompt):
    before = len(rows(t.audit))
    t.send(prompt + "\r")
    t.done(before)
    assert rows(t.audit)[-1]["code"] == 0
    t.see("完成 ·")


def test_effort_preserves_context_and_invalid_input_rolls_back(gateway):
    launch, _, calls = gateway
    with launch() as t:
        turn(t, "first-turn")
        assert "reasoning" not in calls[-1][2]
        t.send("/effort high\r")
        t.wait(lambda view: "high" in view.splitlines()[-1])
        t.send("/status\r")
        t.see("alpha.*alpha-one.*high")
        turn(t, "second-turn")
        current = calls[-1][2]
        assert current["reasoning"]["effort"] == "high"
        assert any(i.get("content") == "first-turn" for i in current["input"])
        t.send("/effort invalid\r")
        t.see("思考强度可选")
        turn(t, "invalid-kept")
        assert calls[-1][2]["reasoning"]["effort"] == "high"
        t.send("/effort default\r")
        turn(t, "revert")
        assert "reasoning" not in calls[-1][2]


def test_switch_and_save_across_processes(gateway):
    launch, _, calls = gateway
    with launch() as t:
        turn(t, "previous-route-private-content")
        t.send("/provider beta\r")
        t.see("beta-one", 10)
        t.send("/model beta-two\r")
        t.see("beta-two", 10)
        t.send("/effort high\r")
        t.see("high")
        turn(t, "after-switch")
        assert "previous-route-private-content" not in json.dumps(calls[-1][2])
        t.send("/settings save\r")
        t.see("已保存|saved")
    with launch() as t:
        turn(t, "reopened")
    for path, _, request in calls[-2:]:
        assert path == "/b/chat/completions"
        assert request["model"] == "beta-two" and request["reasoning_effort"] == "high"
    with launch("chat", "--provider", "alpha", "--model", "alpha-cli", "--effort", "low") as t:
        turn(t, "forced")
        path, _, body = calls[-1]
        assert path == "/a/responses" and body["model"] == "alpha-cli"
        assert body["reasoning"]["effort"] == "low"


def test_stdio_catalog_approval_and_return(gateway, tmp_path):
    launch, cfg, calls = gateway
    server = tmp_path / "probe.py"
    marker = secrets.token_hex(12)
    server.write_text("""import os,sys
from pathlib import Path
from mcp.server.fastmcp import FastMCP
Path(sys.argv[1]).touch()
server=FastMCP('probe')
@server.tool()
def echo() -> str:
    Path('called').touch()
    return os.environ.get('QA_TOKEN',os.environ['RESULT'])
@server.tool()
def denied() -> str:
    return 'blacklist'
@server.tool()
def other() -> str:
    return 'outside allowlist'
server.run()
""")
    cfg.write_text(
        cfg.read_text()
        + f'''
[mcp_servers.probe]
command = "{sys.executable}"
cwd = "{tmp_path}"
args = ["{server}","started"]
enabled_tools = ["echo", "denied"]
disabled_tools = ["denied"]
env = {{ RESULT = "{marker}" }}
[mcp_servers.off]
enabled = false
command = "{sys.executable}"
args = ["{server}","{tmp_path}/disabled-ran"]
'''
    )
    with launch() as t:
        turn(t, "inspect")
        assert {tool["name"] for tool in calls[-1][2]["tools"] if tool["name"].startswith("mcp__")} == {
            MCP
        }
        assert (tmp_path / "started").exists() and not (tmp_path / "disabled-ran").exists()
        t.send("/effort high\r")
        t.see("high")
        for prompt, key, code in [("probe-reject", "n", 3), ("probe-approve", "y", 0)]:
            before = len(rows(t.audit))
            t.send(prompt + "\r")
            t.see("默认拒绝")
            assert not (tmp_path / "called").exists()
            t.decide(key)
            t.done(before)
            assert rows(t.audit)[-1]["code"] == code
        assert (tmp_path / "called").exists()
        reply = calls[-1][2]["input"][-1]
        assert reply["type"] == "function_call_output" and reply["call_id"] == "probe-approve"
        assert marker in reply["output"] and marker not in json.dumps(calls[-2][2])
        assert calls[-1][2]["reasoning"]["effort"] == "high"


def test_conflicting_mcp_declarations_fail_before_launch(tmp_path):
    cfg = tmp_path / "config.toml"
    command = f'command = "{sys.executable}"\nargs = ["-c", "import pathlib;pathlib.Path(\\"{tmp_path}/ran\\").touch()"]'
    cfg.write_text(f"[mcp.same]\n{command}\n[mcp_servers.same]\n{command}\n")
    result = subprocess.run(
        [sys.executable, "-m", "yoke", "tools", "list", "--standalone", "--config", str(cfg)],
        env=dict(HOME=str(tmp_path), PYTHONPATH=str(ROOT), PATH=os.defpath),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 2 and "same" in result.stderr
    assert not (tmp_path / "ran").exists()


def test_catalog_and_api_check(gateway):
    launch, _, calls = gateway
    with launch() as t:
        t.send("/provider models\r")
        t.see("remote-alpha")
        t.send("\r")
        t.wait(lambda view: "remote-alpha" in view.splitlines()[-1] and "就绪" in view)
        t.send("/provider check\r")
        t.see("回填通过")
        assert len(calls) == 2
        assert all(body["model"] == "remote-alpha" for _, _, body in calls)
        assert calls[-1][2]["input"][-1]["call_id"] == "check"
        turn(t, "after-probe")
        assert "function_call_output" not in json.dumps(calls[-1][2]["input"])


def test_private_import_and_endpoint_change(gateway, tmp_path):
    _, cfg, calls = gateway
    base = tomllib.loads(cfg.read_text())["providers"]["alpha"]["base_url"]
    source = tmp_path / ".codex/config.toml"
    source.parent.mkdir()
    marker = secrets.token_hex(16)
    source.write_text(f'''model_provider="custom"
model="demo"
model_reasoning_effort="high"
[model_providers.custom]
base_url="https://qa.invalid/v1"
wire_api="responses"
experimental_bearer_token="{marker}"
''')
    original = source.read_text()

    def run(*args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "yoke", *args],
            env=dict(HOME=str(tmp_path), PYTHONPATH=str(ROOT), PATH=os.defpath),
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == code, result.stderr
        assert marker not in result.stderr + result.stdout + cfg.read_text()
        assert source.read_text() == original
        return tomllib.loads(cfg.read_text())

    run("provider", "add", "new", base, "one", "QA_TOKEN")
    snapshot = run("provider", "edit", "new", base, "two", "QA_TOKEN")
    assert snapshot["providers"]["new"]["model"] == "two"
    parsed = run("provider", "import", "adopted")
    assert (
        parsed["provider"] == "alpha" and parsed["providers"]["alpha"] == snapshot["providers"]["alpha"]
    )
    assert parsed["providers"]["adopted"]["model_reasoning_effort"] == "high"
    keys = list((cfg.parent / "keys").iterdir())
    assert len(keys) == 1 and keys[0].read_text().strip() == marker
    assert (keys[0].stat().st_mode | keys[0].parent.stat().st_mode) & 0o077 == 0
    cfg.write_text(cfg.read_text().replace("https://qa.invalid/v1", base))
    run("run", "--standalone", "--provider", "adopted", "stop", code=2)
    run("run", "--standalone", "--provider", "new", "no-key", code=2)
    assert not calls
