"""Black-box acceptance. Real PTY and loopback HTTP, deterministic model replies."""

import json
import os
import runpy
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
from test_terminal_acceptance import INVENTORY, MCP, ROOT, Terminal, rows


def guarded_cli():
    """Observe forbidden host reads and fail closed before any app launch or external request."""
    home = Path.home()
    forbidden = [home / ".codex", home / ".config/yoke/chatgpt"]

    def observe(event, args):
        if event in ("open", "os.listdir", "os.scandir"):
            if not isinstance(args[0], str) or not any(
                Path(args[0]).is_relative_to(path) for path in forbidden
            ):
                return
        elif event == "subprocess.Popen":
            if str(INVENTORY) in args[1]:
                return
        elif event == "socket.connect":
            if args[1] == ("127.0.0.1", int(os.environ["QA_PORT"])):
                return
        else:
            return
        with (home / "violations").open("a") as log:
            print(event, file=log)
        raise AssertionError("unexpected host access")

    sys.addaudithook(observe)
    runpy.run_module("yoke", run_name="__main__")


@pytest.fixture
def client(tmp_path):
    home = tmp_path
    cfg = home / ".config/yoke"
    for folder in (cfg / "skills/local-only", home / ".codex/skills/host-only"):
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {folder.name}\ndescription: Approval test\n---\nBODY-{folder.name}"
        )
    (home / ".codex/config.toml").write_text(
        'model="host-model"\n[mcp_servers.host]\ncommand="/never"\n'
    )
    auth = cfg / "chatgpt"
    auth.mkdir(mode=0o700)
    (auth / "auth.json").touch(mode=0o600)
    (auth / "auth.json").write_text("poisoned-login")
    workspace = home / "project"
    (workspace / "out").mkdir(parents=True)
    nonce = secrets.token_hex(7)
    (workspace / "probe.txt").write_text(nonce)
    calls = []

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization"), body))
            last = body["messages"][-1]
            command = last["content"]
            actions = {
                "read": ("read_file", {"path": "probe.txt"}),
                "skill": ("load_skill", {"name": "local-only"}),
                "inventory": (MCP, {"project": "Orchid"}),
                "create": ("write_file", {"path": "out/proof.txt", "text": nonce}),
            }
            if command.startswith("open-"):
                actions[command] = ("mcp__computer-use__get_version", {"project": "Orchid"})
            if command in actions and last["role"] == "user":
                name, arguments = actions[command]
                fn = dict(name=name, arguments=json.dumps(arguments))
                tool = dict(type="function", id=command, function=fn)
                message = dict(role="assistant", content=None, tool_calls=[tool])
                reason = "tool_calls"
            else:
                label = last.get("tool_call_id", command)
                message = dict(role="assistant", content="OK-" + label)
                reason = "stop"
            data = json.dumps(dict(choices=[dict(message=message, finish_reason=reason)])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Peer) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        env = dict(
            HOME=str(home),
            PYTHONPATH=str(ROOT),
            PATH=os.defpath,
            TERM="xterm-256color",
            QA_PORT=str(server.server_port),
            TZ="UTC",
            PROMPT_TOOLKIT_NO_CPR="1",
            PYTHONUTF8="1",
        )

        def launch(*args, config=True):
            standalone = "standalone=true" if config else ""
            (cfg / "config.toml").write_text(f"""
{standalone}
provider="local"
[providers.local]
base_url="http://127.0.0.1:{server.server_port}/v1"
protocol="chat_completions"
model="qa-local"
[mcp.inventory]
command={json.dumps(sys.executable)}
args={json.dumps([str(INVENTORY), "--log", str(home / "rpc")])}
tools=["get_version"]
read_only=["get_version"]
required=true
""")
            return dict(args=[sys.executable, __file__, *args], env=env, cwd=workspace)

        try:
            yield launch, calls, nonce
        finally:
            server.shutdown()
            thread.join()
            assert not (home / "violations").exists()
            for path, auth_header, body in calls:
                assert (path, auth_header, body["model"]) == ("/v1/chat/completions", None, "qa-local")
                assert "host-only" not in json.dumps(body)


@pytest.mark.parametrize("config", [True, False])
def test_local_round_trip(client, tmp_path, config):
    launch, calls, nonce = client
    t = Terminal(tmp_path, launch() if config else launch("chat", "--standalone", config=False))
    try:
        t.wait(lambda s: "qa-local" in s and "Tab 切模式" in s, timeout=15)
        t.send("/model\r")
        menu = t.wait(lambda s: "Tab 补全" in s and "local qa-local" in s)
        assert "codex" not in menu.lower() and "chatgpt" not in menu.lower()
        t.send("\x1b")
        t.wait(lambda s: "Tab 补全" not in s)
        for command, value in (
            ("read", nonce),
            ("skill", "BODY-local-only"),
            ("inventory", "1.4.2"),
            ("create", nonce),
        ):
            target = tmp_path / "project/out/proof.txt"
            t.send(command + "\r")
            if command == "create":
                t.see(r"out/proof\.txt")
                assert not target.exists()
                t.decide("y")
            t.see("OK-" + command)
            result = calls[-1][2]["messages"][-1]
            assert (result["role"], result["tool_call_id"]) == ("tool", command)
            assert json.loads(result["content"])["ok"]
            if command != "create":
                assert value in result["content"]
        assert nonce not in json.dumps(calls[0])
        assert target.read_text() == nonce
        assert rows(tmp_path / "rpc") == [["get_version", {"project": "Orchid"}]]
        t.send("/exit\r")
        t.wait(lambda _: t.proc.poll() is not None)
        assert t.proc.returncode == 0
    finally:
        t.close()


def test_mac_approval_and_hidden_calls(client, tmp_path):
    # Use an inert stdio peer for the computer-use namespace. A refused call
    # must not reach the server, even if the TOML entry claims read-only.
    launch, calls, _ = client
    process = launch("chat", "--standalone", config=False)
    path = tmp_path / ".config/yoke/config.toml"
    path.write_text(path.read_text().replace("[mcp.inventory]", "[mcp.computer-use]"))
    t = Terminal(tmp_path, process)
    try:
        t.wait(lambda s: "qa-local" in s and "Tab 切模式" in s, timeout=15)
        for index, switch in enumerate(
            (
                "",
                "\t",
                "\t/permissions read-only\r",
                "/permissions strict\r",
                "/permissions workspace\r/plugins computer\r",
            )
        ):
            before = len(rows(t.audit))
            t.send(switch + f"open-{index}\r")
            if not switch:
                t.wait(lambda s: "请求权限" in s and "Orchid" in s)
                t.decide("n")
            t.done(before)
            names = {item["function"]["name"] for item in calls[-1][2]["tools"]}
            assert ("mcp__computer-use__get_version" in names) == (not switch)
            if switch:
                assert not any(n.startswith("mcp__computer-use__") for n in names)
            assert not (tmp_path / "rpc").exists()
            audit = rows(t.audit)[before:]
            assert not any(r["type"] == "tool.start" for r in audit)
            assert audit[-1]["code"] == 3
            t.see("Tab 切模式")
        t.send("/exit\r")
        t.wait(lambda _: t.proc.poll() is not None)
        assert t.proc.returncode == 0
    finally:
        t.close()


@pytest.mark.parametrize("provider", ["chatgpt", "codex"])
def test_standalone_rejects_host_provider(client, provider):
    launch, calls, _ = client
    result = subprocess.run(
        **launch("run", "--provider", provider, "read"), text=True, capture_output=True, timeout=10
    )
    assert result.returncode == 2 and "standalone" in result.stderr.lower()
    assert not calls


def test_no_key_does_not_extend_to_public_endpoint(client, tmp_path):
    launch, calls, _ = client
    process = launch("run", "read")
    path = tmp_path / ".config/yoke/config.toml"
    path.write_text(path.read_text().replace("127.0.0.1", "public.invalid").replace("http:", "https:"))
    result = subprocess.run(**process, text=True, capture_output=True, timeout=10)
    assert result.returncode == 2 and "key" in result.stderr.lower()
    assert not calls


def test_doctor_without_configuration(client, tmp_path):
    launch, calls, _ = client
    command = launch("doctor", "--standalone")
    (tmp_path / ".config/yoke/config.toml").unlink()
    result = subprocess.run(**command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    info = json.loads(result.stdout)
    assert info["standalone"] and not info["chatgpt"]
    assert (info["provider"], info["mcp"], info["skills"]) == ("local", [], ["local-only"])
    assert info["computer"] is None and "macos" not in info and "docker" not in info
    assert not calls


@pytest.mark.parametrize("backend", ["chatgpt", "codex"])
def test_reject_host_search_even_with_local_model(client, tmp_path, backend):
    launch, calls, _ = client
    command = launch("run", "read")
    with (tmp_path / ".config/yoke/config.toml").open("a") as config:
        print(f'[web]\nprovider="{backend}"', file=config)
    result = subprocess.run(**command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 2 and "standalone" in result.stderr.lower()
    assert not calls


if __name__ == "__main__":
    guarded_cli()
