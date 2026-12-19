"""Exercise the public CLI across fresh processes. Only model HTTP is simulated."""

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "examples/inventory.py"
MCP = "mcp__inventory__get_version"
DS = "https://api.deepseek.com/responses"
CHAT = "https://other.invalid/v1/chat/completions"
KEYS = {
    "DEEPSEEK_API_KEY": "ds-fixture",
    "OTHER_KEY": "other-fixture",
    "OPENAI_API_KEY": "decoy-fixture",
}
CONFIG = """
[providers.other]
protocol = "chat_completions"
model = "other-model"
base_url = "https://other.invalid/v1"
api_key_env = "OTHER_KEY"
"""


def simulate_cli():
    """Run in a child. Keep the true SDK, CLI argument parsing, dispatch and MCP."""
    home = Path.home()
    script = iter(json.loads(os.environ["SCRIPT"]))

    def audit(event, args):
        if event in ("subprocess.Popen", "os.posix_spawn", "os.exec", "os.system"):
            if str(INVENTORY) not in args[1]:
                (home / "unexpected-child").touch()
                raise AssertionError("Only inventory may start")
        if event == "socket.connect":
            raise AssertionError("Unexpected network")

    async def respond(self, request):
        body = json.loads(await request.aread())
        token = request.headers.get("authorization")
        source = next((k for k, v in KEYS.items() if token == "Bearer " + v), None)
        with (home / "requests").open("a") as stream:
            print(json.dumps([str(request.url), source, body]), file=stream)
        action = next(script)
        if action == "overflow":
            return httpx.Response(
                400,
                json={
                    "error": {
                        "type": "invalid_request_error",
                        "message": "context limit",
                        "code": "context_length_exceeded",
                    }
                },
            )
        if "messages" in body:
            msg = dict(role="assistant", content=action)
            if action == "clock":
                msg.update(
                    content=None,
                    tool_calls=[
                        dict(
                            type="function",
                            id="id-clock",
                            function=dict(name="clock_now", arguments="{}"),
                        )
                    ],
                )
            choice = dict(
                index=0, message=msg, finish_reason="tool_calls" if action == "clock" else "stop"
            )
            return httpx.Response(
                200,
                json=dict(
                    id="chat", object="chat.completion", created=1, model=body["model"], choices=[choice]
                ),
            )
        if action in ("read-private", "read-hardlink"):
            target = "other.txt" if action == "read-hardlink" else ".local/state/yoke/sessions/demo.json"
            item = dict(
                type="function_call",
                name="read_file",
                id="fc_read",
                call_id="id-read",
                arguments=json.dumps({"path": target}),
                status="completed",
            )
        elif action == "inventory":
            item = dict(
                type="function_call",
                name=MCP,
                id="fc_one",
                call_id="id-mcp",
                arguments='{"project":"Orchid"}',
                status="completed",
            )
        else:
            item = dict(
                type="message",
                role="assistant",
                id="msg_reply",
                status="completed",
                content=[dict(type="output_text", text=action, annotations=[])],
            )
        response = dict(
            id="resp_reply",
            object="response",
            model=body["model"],
            created_at=1,
            status="completed",
            output=[item],
        )
        if body.get("stream"):
            event = dict(type="response.completed", response=response)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text="event: response.completed\ndata: " + json.dumps(event) + "\n\n",
            )
        return httpx.Response(200, json=response)

    sys.addaudithook(audit)
    httpx.AsyncHTTPTransport.handle_async_request = respond
    runpy.run_module("yoke", run_name="__main__")


@pytest.fixture
def invoke(tmp_path):
    config = tmp_path / ".config/yoke"
    config.mkdir(parents=True)
    posts = tmp_path / "requests"

    def run(
        commands,
        script,
        extra="",
        *,
        saved=False,
        workspace="app",
        missing_key=False,
        provider="deepseek",
    ):
        posts.write_text("")
        (config / "config.toml").write_text(CONFIG + extra)
        work = tmp_path / workspace
        work.mkdir(exist_ok=True)
        env = dict(
            KEYS,
            HOME=str(tmp_path),
            PATH=os.defpath,
            TZ="UTC",
            SCRIPT=json.dumps(script),
            OPENAI_BASE_URL="https://decoy.invalid/v1",
        )
        if missing_key:
            del env["DEEPSEEK_API_KEY"]
        argv = [sys.executable, __file__, "chat", "--workspace", str(work), "--provider", provider]
        if provider == "deepseek":
            argv += ["--model", "deepseek-flash"]
        if saved:
            argv += ["--session", "demo"]
        result = subprocess.run(
            argv,
            cwd=ROOT,
            env=env,
            input=commands + "\n/exit\n",
            text=True,
            capture_output=True,
            timeout=30,
        )
        out = result.stdout + result.stderr
        assert not (tmp_path / "unexpected-child").exists(), out
        assert "Traceback" not in out, out
        assert not any(v in out + posts.read_text() for v in KEYS.values())
        for path in (tmp_path / ".local/state/yoke").rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                assert not any(v.encode() in data for v in KEYS.values())
        requests = [json.loads(line) for line in posts.read_text().splitlines()]
        for url, key, body in requests:
            assert url in (DS, CHAT)
            if url == DS:
                assert key == "DEEPSEEK_API_KEY" and body["model"] == "deepseek-flash"
                assert "include" not in body and "encrypted_content" not in json.dumps(body)
            else:
                assert key == "OTHER_KEY" and body["model"] == "other-model"
        return result.returncode, out, requests

    return run


def imported(home, policy):
    codex = home / ".codex"
    skill = codex / "skills/blue-check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: blue-check\ndescription: Check version\n---\nLIST-99")
    args = [str(INVENTORY), "--log", str(home / "rpc")]
    (codex / "config.toml").write_text(f"""
[mcp_servers.inventory]
command = {json.dumps(sys.executable)}
args = {json.dumps(args)}
[mcp_servers.forbidden]
command = {json.dumps(sys.executable)}
args = ["-V"]
""")
    return f"""
[imports.codex]
enabled = true
import_mcp = true
import_skills = true
mcp_allowlist = ["inventory"]
[mcp.inventory]
required = true
tools = ["get_version"]
{policy} = ["get_version"]
"""


def test_import_and_resume_without_replaying_actions(tmp_path, invoke):
    cfg = imported(tmp_path, "read_only")
    code, out, posts = invoke(
        "/tools\n/mcp\n/skills\nremember-148", ["inventory", "reply-551"], cfg, saved=True
    )
    assert code == 0 and "reply-551" in out and "blue-check" in out and MCP in out, out
    assert len(posts) == 2
    assert MCP in [tool["name"] for tool in posts[0][2]["tools"]]
    call, result = posts[1][2]["input"][-2:]
    assert call["call_id"] == result["call_id"] == "id-mcp"
    assert result["type"] == "function_call_output" and "1.4.2" in result["output"]

    code, out, posts = invoke("/model other\nrecall", ["recalled"], cfg, saved=True)
    assert code == 0 and "recalled" in out and len(posts) == 1, out
    assert posts[0][0] == DS
    saved = json.dumps(posts[0][2]["input"])
    assert all(marker in saved for marker in ("remember-148", "reply-551", "1.4.2"))
    assert [json.loads(s) for s in (tmp_path / "rpc").read_text().splitlines()] == [
        ["get_version", {"project": "Orchid"}]
    ]
    for wrong in (dict(workspace="elsewhere"), dict(provider="other")):
        code, out, posts = invoke("recall", ["unexpected"], cfg, saved=True, **wrong)
        assert code != 0 and not posts, out


def test_other_session_cannot_read_saved_private_history(tmp_path, invoke):
    code, out, _ = invoke("private-marker-67", ["stored"], saved=True)
    path = tmp_path / ".local/state/yoke/sessions/demo.json"
    assert code == 0 and "private-marker-67" in path.read_text(), out
    for action in ("read-private", "read-hardlink"):
        if action == "read-hardlink":
            os.link(path, tmp_path / "other.txt")
        _, out, posts = invoke("access archive", [action, "followup"], workspace=".")
        assert posts and "read_file" in out, out
        assert "private-marker-67" not in json.dumps(posts)
        assert "denied" in out


def test_approval_required_on_pipe(tmp_path, invoke):
    _, out, posts = invoke("check version", ["inventory"], imported(tmp_path, "ask"))
    assert len(posts) == 1 and MCP in json.dumps(posts[0][2]["tools"]), out
    assert not (tmp_path / "rpc").exists()
    assert "denied" in out.lower(), out


def test_provider_switch_isolates_history_and_converts_tool_calls(invoke):
    code, out, posts = invoke(
        "private-389\n/model other\nwhat time", ["private-109", "clock", "replied"]
    )
    assert code == 0 and "replied" in out, out
    assert [p[0] for p in posts] == [DS, CHAT, CHAT]
    assert "private-" not in json.dumps(posts[1:])
    call, result = posts[-1][2]["messages"][-2:]
    assert call["tool_calls"][0]["id"] == result["tool_call_id"] == "id-clock"
    assert result["role"] == "tool" and "local_date" in result["content"]


def test_missing_key_never_uses_decoy(invoke):
    code, out, posts = invoke("who", ["unexpected"], missing_key=True)
    assert code != 0 and not posts and "DEEPSEEK_API_KEY" in out, out


def test_compaction_stops_after_one_recovery(invoke):
    prompts = ["keep-goal", "prior-a", "prior-b", "prior-c", "recent-turn", "followup"]
    script = ["a" * 2500] * 5 + ["overflow", "overflow", "wrong-retry"]
    cfg = "[context]\nkeep_recent_turns = 1\n"
    _, out, posts = invoke("\n".join(prompts), script, cfg)
    assert len(posts) == 7 and "wrong-retry" not in out, out[-600:]
    assert len(json.dumps(posts[-1])) < len(json.dumps(posts[-2]))


@pytest.mark.parametrize("trigger", ["manual", "auto", "overflow"])
def test_compaction_preserves_goal_and_recent_turn(invoke, trigger):
    prompts = ["goal-643", "old-a", "old-b", "old-c", "recent-548"]
    script = ["a" * 2500] * 4 + ["keep-157"]
    cfg = "[context]\nkeep_recent_turns = 1\n"
    if trigger == "manual":
        prompts += ["/context", "/compact", "/context"]
    elif trigger == "auto":
        cfg += "window_tokens = 3400\ncompact_threshold = 0.7\ntarget_ratio = 0.4\n"
    else:
        script.append("overflow")
    code, out, posts = invoke("\n".join(prompts + ["followup"]), script + ["finished-136"], cfg)
    assert code == 0 and "finished-136" in out, out[-600:]
    assert len(posts) == len(script) + 1
    last = json.dumps(posts[-1][2]["input"])
    assert all(s in last for s in ("goal-643", "recent-548", "keep-157", "followup"))
    assert last.count("a" * 2500) < 4
    if trigger == "manual":
        assert "estimated_tokens" in out and "compactions" in out
    if trigger == "overflow":
        assert len(last) < len(json.dumps(posts[-2][2]["input"]))


if __name__ == "__main__":
    simulate_cli()
