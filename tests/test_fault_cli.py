"""Real CLI + TCP loopback, synthetic Responses API. No network credentials."""

import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_terminal_acceptance import Terminal, rows

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.getenv("YOKE_TEST_LOOPBACK") != "1", reason="requires loopback sockets")
@pytest.mark.parametrize("timeout", [False, True])
def test_after_write(tmp_path, timeout):
    marker = secrets.token_hex(8)
    faults = (["timeout"] if timeout else []) + [429, 503]
    calls = []
    release = threading.Event()

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/v1/responses"
            assert not self.headers.get("Authorization")
            calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            n = len(calls)
            code = 200
            if n == 1:
                item = dict(
                    type="function_call",
                    name="write_file",
                    call_id="w",
                    arguments=json.dumps(dict(path="out/test", text=marker)),
                )
            elif n <= 1 + len(faults):
                code = faults[n - 2]
                if code == "timeout":
                    release.wait(20)
                    return
            else:
                item = dict(
                    type="message",
                    role="assistant",
                    content=[dict(type="output_text", text="recovered-" + marker)],
                )
            result = dict(status="completed", output=[item]) if code == 200 else {}
            data = json.dumps(result).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    project = tmp_path / "app"
    (project / "out").mkdir(parents=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        config = tmp_path / "test.toml"
        config.write_text(f"""standalone=true
provider="fixture"
[providers.fixture]
base_url="http://127.0.0.1:{server.server_port}/v1"
protocol="responses"
model="primary"
timeout_sec=1
retries={len(faults) - 1}
fallback_model="secondary"
""")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        env = dict(HOME=str(tmp_path), PATH=os.defpath, TERM="xterm-256color", PROMPT_TOOLKIT_NO_CPR="1")
        launch = dict(
            args=[
                sys.executable,
                "-m",
                "yoke",
                "chat",
                "--workspace",
                str(project),
                "--config",
                str(config),
            ],
            cwd=ROOT,
            env=env,
        )
        term = Terminal(tmp_path, launch)
        try:
            term.see("Tab 切模式", 15)
            term.send("Write a unique marker to out/test and confirm.\r")
            panel = term.see("默认拒绝", 10)
            assert "write_file" in panel and marker in panel and "out/test" in panel
            term.decide("y")
            term.see("recovered-" + marker, 15)
            term.send("/exit\r")
            term.wait(lambda view: term.proc.poll() is not None, 10)
            assert term.proc.returncode == 0
        finally:
            release.set()
            term.close()
            server.shutdown()
            worker.join(5)
    assert (project / "out/test").read_text() == marker
    assert [c["model"] for c in calls] == ["primary"] * (len(faults) + 1) + ["secondary"]
    assert all(c["input"] == calls[1]["input"] for c in calls[2:])
    outputs = [o for o in calls[1]["input"] if o.get("type") == "function_call_output"]
    assert len(outputs) == 1 and outputs[0]["call_id"] == "w"
    events = rows(term.audit)
    assert [r["name"] for r in events if r["type"] == "tool.start"] == ["write_file"]
    assert [r["allowed"] for r in events if r["type"] == "approval"] == [True]
    assert [r["reason"] for r in events if r["type"] == "model.retry"] == [
        "timeout" if f == "timeout" else f"provider_http_{f}" for f in faults
    ]
    assert events[-1]["status"] == "completed"
