"""Independent system checks. Actual CLI, PTY, local HTTP, tools and disposable files."""

import json
import os
import secrets
import subprocess
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Barrier, Event, Thread
from types import SimpleNamespace

import pytest
from test_terminal_acceptance import ROOT, Terminal, rows


def invoke(name, **args):
    return dict(
        type="function_call", name=name, arguments=json.dumps(args), call_id=secrets.token_hex(8)
    )


def answer(text):
    return dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])


def serialize(body):
    return json.dumps(body, ensure_ascii=False)


@pytest.fixture
def lab(tmp_path):
    work = tmp_path / "project" / "src"
    work.mkdir(parents=True)
    (work.parent / ".git").mkdir()
    cfg = tmp_path / ".config/yoke/config.toml"
    cfg.parent.mkdir(parents=True, mode=0o700)
    token = secrets.token_hex(16)
    calls = []
    scripts = {}
    env = dict(
        HOME=str(tmp_path),
        PATH=os.defpath,
        TZ="UTC",
        PYTHONPATH=str(ROOT),
        TERM="xterm-256color",
        PROMPT_TOOLKIT_NO_CPR="1",
        QA_TOKEN=token,
    )

    class Gateway(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/responses" or self.headers.get("Authorization") != "Bearer " + token:
                return self.send_error(403)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            last = body["input"][-1]
            prompt = last.get("content", "")
            if last.get("type") == "function_call_output":
                item = lab_state.reply(body) or answer("QA-" + last["output"][:240])
            else:
                item = scripts.get(prompt, answer("ACK-" + prompt[:60]))
            if callable(item):
                item = item(body)
            data = json.dumps(dict(status="completed", output=[item])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except BrokenPipeError:
                pass

    @contextmanager
    def launch(*args, cwd=work, entry=None):
        argv = [sys.executable, *(entry or ["-m", "yoke"]), "chat", *args]
        t = Terminal(tmp_path, dict(args=argv, env=env, cwd=cwd))
        try:
            t.resize(148, 36)
            t.see("就绪", 15)
            yield t
            t.send("/exit\r")
            t.wait(lambda v: t.proc.poll() is not None, 10)
            assert t.proc.returncode == 0
            assert token.encode() not in t.raw
            if t.audit.exists():
                assert token not in t.audit.read_text()
        finally:
            t.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
        cfg.write_text(f"""standalone=true
provider="qa"
[providers.qa]
base_url="http://127.0.0.1:{server.server_port}/v1"
api_key_env="QA_TOKEN"
model="qa-model"
model_reasoning_effort="low"
vision=true
[context]
keep_recent_turns=1
""")
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            lab_state = SimpleNamespace(
                launch=launch,
                calls=calls,
                scripts=scripts,
                cfg=cfg,
                work=work,
                token=token,
                reply=lambda _: None,
            )
            yield lab_state
        finally:
            server.shutdown()
            thread.join()
            assert token not in serialize(calls)


def turn(t, prompt, approval=None, inspect=None, timeout=8):
    before = len(rows(t.audit))
    t.send(prompt + "\r")
    if approval:
        view = t.see("默认拒绝")
        if inspect:
            inspect(view)
        t.send(approval)
    t.wait(lambda v: any(e["type"] == "turn.end" for e in rows(t.audit)[before:]), timeout)
    return rows(t.audit)[before:]


def test_red_patch_green_diff_rollback(lab):
    src = lab.work / "calc.py"
    before = b"def add(a,b):\n    return a-b\n"
    src.write_bytes(before)

    def run():
        return subprocess.run(
            [sys.executable, "-B", "-c", "from calc import add; assert add(7,2)==9"],
            cwd=lab.work,
            capture_output=True,
        )

    result = run()
    assert result.returncode and b"AssertionError" in result.stderr
    patch = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a,b):\n-    return a-b\n+    return a+b\n"
    lab.scripts.update(
        fix=invoke("apply_patch", path=src.name, patch=patch),
        changes=invoke("file_diff", path=src.name),
        undo=invoke("rollback_file", path=src.name),
    )

    def preview(view):
        assert src.read_bytes() == before
        assert "return a-b" in view and "return a+b" in view

    with lab.launch() as t:
        assert turn(t, "fix", "y", preview)[-1]["code"] == 0
        assert run().returncode == 0
        assert turn(t, "changes")[-1]["code"] == 0
        diff = lab.calls[-1]["input"][-1]["output"]
        assert "-    return a-b" in diff and "+    return a+b" in diff
        assert turn(t, "undo", "y")[-1]["code"] == 0
        assert src.read_bytes() == before


def test_approved_target_changed(lab):
    src = lab.work / "demo.py"
    src.write_text("x=1")
    lab.scripts["edit"] = invoke("edit_file", path=src.name, old="1", new="2")
    with lab.launch() as t:
        events = turn(t, "edit", "y", lambda _: src.write_text("x=1 # user"))
        assert not any(e["type"] == "tool.start" for e in events)
        assert src.read_text() == "x=1 # user"


def test_forbidden_edits(lab):
    outside = lab.work.parent / "personal.txt"
    outside.write_text("original")
    (lab.work / "link").symlink_to(outside)
    targets = ["link", "../personal.txt", ".git/data", ".venv/data", "dup"]
    for path in targets[2:]:
        dest = lab.work / path
        dest.parent.mkdir(exist_ok=True)
        dest.write_text("original original" if path == "dup" else "original")
    with lab.launch() as t:
        turn(t, "tools")
        assert "edit_file" in {tool["name"] for tool in lab.calls[-1]["tools"]}
        for path in targets:
            lab.scripts[path] = invoke("edit_file", path=path, old="original", new="overwrite")
            events = turn(t, path)
            assert not any(e["type"] == "tool.start" for e in events)
            assert "overwrite" not in (lab.work / path).read_text()
    assert outside.read_text() == "original"


@pytest.mark.parametrize(
    "options", [("--mode", "plan"), ("--sandbox", "read-only"), ("--sandbox", "strict")]
)
def test_no_desktop_or_writes(lab, options):
    with lab.launch(*options) as t:
        turn(t, "inventory")
        allowed = {t["name"] for t in lab.calls[-1]["tools"]}
        assert "read_file" in allowed and not allowed.intersection(
            {"edit_file", "rollback_file", "apply_patch"}
        )
        assert not any(n.startswith("computer_") for n in allowed)
        lab.scripts["force"] = invoke("edit_file", path="never", old="", new="oops")
        events = turn(t, "force")
        assert not any(e["type"] == "tool.start" for e in events)
        assert not (lab.work / "never").exists()


def test_computer_rejection_stops_before_host(lab):
    lab.cfg.write_text(
        lab.cfg.read_text()
        + """[computer]
enabled=true
native=true
apps=["Calculator"]
"""
    )
    lab.scripts.update(deny=invoke("computer_apps"), forbidden=invoke("computer_launch", app="OtherApp"))
    with lab.launch() as t:
        turn(t, "catalog")
        tools = {t["name"] for t in lab.calls[-1]["tools"]}
        assert {
            "computer_apps",
            "computer_windows",
            "computer_launch",
            "computer_window_observe",
            "computer_window_act",
        } <= tools
        for prompt, reply in [("deny", "n"), ("forbidden", None)]:
            events = turn(t, prompt, reply)
            assert not any(e["type"] == "tool.start" for e in events)
            assert events[-1]["code"] == 3


def test_project_rules_memory_fork_and_compaction(lab, tmp_path):
    store = tmp_path / ".local/state/yoke/sessions"
    memory = "note-" + secrets.token_hex(8)
    root = "rule-" + secrets.token_hex(8)
    nested = "nested-" + secrets.token_hex(8)
    (tmp_path / "AGENTS.md").write_text("outside-private-scope")
    (lab.work.parent / "AGENTS.md").write_text(root)
    (lab.work / "AGENTS.md").write_text(nested)
    with lab.launch("--session", "origin") as t:
        t.send("/memory add " + memory + "\r")
        t.see("已保存项目记忆")
        for n in range(5):
            prompt = f"phase-{n}"
            lab.scripts[prompt] = answer("long output " + ("x" * 1200))
            turn(t, prompt)
        t.send("/compact\r")
        t.see("已整理")
        turn(t, "after-compact")
        data = serialize(lab.calls[-1]["input"])
        assert data.index(root) < data.index(nested) and memory in data
        assert "outside-private-scope" not in data
        t.send("/fork branch\r")
        t.wait(lambda v: (store / "branch.json").exists())
        original = (store / "origin.json").read_bytes()
        turn(t, "branch-only")
        assert "after-compact" in serialize(lab.calls[-1]["input"])
        assert (store / "origin.json").read_bytes() == original
    with lab.launch("--session", "origin") as t:
        t.send("/fork branch\r")
        t.see("存在|覆盖|changed|冲突")
        turn(t, "reopened")
        data = serialize(lab.calls[-1]["input"])
        assert memory in data and "branch-only" not in data and "after-compact" in data
    other = tmp_path / "other"
    other.mkdir()
    with lab.launch(cwd=other) as t:
        turn(t, "other-workspace")
        data = serialize(lab.calls[-1]["input"])
        assert not any(marker in data for marker in (memory, root, nested))
    with lab.launch() as t:
        t.send("/memory clear\r")
        t.see("清空|删除|清除")
        turn(t, "cleared")
        assert memory not in serialize(lab.calls[-1]["input"])


def test_actual_parallelism_and_child_isolation(lab):
    tasks = ["look-up-one", "look-up-two"]
    gate = Barrier(2, timeout=3)
    active = []
    synced = []
    markers = [secrets.token_hex(10) for _ in tasks]
    for task, marker in zip(tasks, markers):
        (lab.work / task).write_text(marker)
    lab.scripts["dispatch"] = invoke("parallel_agents", tasks=tasks)

    def lookup(body):
        task = body["input"][-1]["content"]
        active.append(body)
        gate.wait()
        synced.append(task)
        return invoke("read_file", path=task)

    lab.scripts.update(dict.fromkeys(tasks, lookup))
    with lab.launch() as t:
        turn(t, "parent-secret")
        events = turn(t, "dispatch", "y", timeout=12)
        assert sorted(synced) == tasks
        assert events[-1]["code"] == 0
        for request in active:
            assert "parent-secret" not in serialize(request)
            assert request["reasoning"]["effort"] == "low"
            assert {i["name"] for i in request["tools"]} <= {"read_file", "clock_now"}
        results = json.loads(lab.calls[-1]["input"][-1]["output"])["results"]
        assert all(r["status"] == "ok" and marker in r["answer"] for r, marker in zip(results, markers))


def test_child_failures_and_budget(lab):
    tasks = ["read-only", "recurse", "over-budget", "fine"]
    lab.scripts.update(
        {
            "qa-dispatch-malformed": invoke("parallel_agents", tasks=tasks),
            "read-only": invoke("edit_file", path="invalid", old="", new="x"),
            "recurse": invoke("parallel_agents", tasks=["nest-a", "nest-b"]),
            "over-budget": invoke("read_file", path="a"),
        }
    )
    (lab.work / "a").write_text("A")

    def exhaust(body):
        if "over-budget" in serialize(body["input"]) and "qa-dispatch-malformed" not in serialize(
            body["input"]
        ):
            return invoke("read_file", path="a")

    lab.reply = exhaust
    with lab.launch() as t:
        events = turn(t, "qa-dispatch-malformed", "y")
        assert events[-1]["code"] == 0
        assert not (lab.work / "invalid").exists()
        assert not any(c["input"][-1].get("content") == "nest-a" for c in lab.calls)
        results = json.loads(lab.calls[-1]["input"][-1]["output"])["results"]
        assert [r["status"] for r in results] == ["error", "error", "error", "ok"]
        assert (
            sum(
                c["input"][-1].get("type") == "function_call_output"
                and "qa-dispatch-malformed" not in serialize(c)
                and "over-budget" in serialize(c)
                for c in lab.calls
            )
            == 3
        )


def plugin(lab, tmp_path, mode):
    log = tmp_path / "record.log"
    script = tmp_path / "record.py"
    script.write_text("""import os,json,sys,time
from pathlib import Path
mode=sys.argv[1]
data=json.load(sys.stdin)
with Path(__file__).with_suffix('.log').open('a') as f:
    print(json.dumps(dict(**data, leaked=os.getenv('QA_TOKEN'))), file=f)
if data['event']=='before_tool':
    if mode=='timeout':
        time.sleep(20)
    if mode=='deny':
        sys.exit(2)
""")
    lab.cfg.write_text(
        lab.cfg.read_text()
        + f'''[plugins.qa]
command={json.dumps(sys.executable)}
args=[{json.dumps(str(script))},"{mode}"]
events=["session_start","before_tool","after_tool","tool_error","session_end"]
timeout_sec=1
'''
    )
    return log


def test_hook_lifecycle_and_secrets(lab, tmp_path):
    log = plugin(lab, tmp_path, "allow")
    private = secrets.token_hex(10)
    (lab.work / "contents").write_text(private)
    lab.scripts["inspect"] = invoke("read_file", path="contents")
    lab.scripts["absent"] = invoke("read_file", path="missing")
    with lab.launch() as t:
        turn(t, "inspect")
        assert private in serialize(lab.calls[-1])
        turn(t, "absent")
    trace = rows(log)
    assert [r["event"] for r in trace] == [
        "session_start",
        "before_tool",
        "after_tool",
        "before_tool",
        "tool_error",
        "session_end",
    ]
    assert all(not r["leaked"] for r in trace)
    assert private not in log.read_text() and private not in t.audit.read_text()


@pytest.mark.parametrize("mode", ["deny", "timeout"])
def test_hooks_fail_closed(lab, tmp_path, mode):
    log = plugin(lab, tmp_path, mode)
    lab.scripts["do-write"] = invoke("write_file", path="out/log", text="denied")
    (lab.work / "out").mkdir()
    with lab.launch() as t:
        t.send("do-write\r")
        screen = t.wait(lambda v: "默认拒绝" in v or any(r["type"] == "turn.end" for r in rows(t.audit)))
        if "默认拒绝" in screen:
            t.send("y")
        t.done(0)
        assert any(r["event"] == "before_tool" for r in rows(log))
        assert not (lab.work / "out/log").exists()
        assert not any(r["type"] == "tool.start" for r in rows(t.audit))
        assert any(r["type"] == "turn.end" and r["code"] for r in rows(t.audit))


def test_parallel_cancel_stops_children(lab):
    release = Event()
    started = []

    def stall(body):
        started.append(body)
        release.wait(timeout=8)
        return answer("late-result-qa")

    lab.scripts.update(
        wait=invoke("parallel_agents", tasks=["slow-a", "slow-b"]), **{"slow-a": stall, "slow-b": stall}
    )
    with lab.launch() as t:
        try:
            t.send("wait\r")
            t.see("默认拒绝")
            t.send("y")
            t.wait(lambda v: len(started) == 2)
            t.send("\x1b")
            t.done(0)
            trace = rows(t.audit)
            assert trace[-1]["code"] == 130
            assert sum(r["type"] == "agent.end" for r in trace) == 2
        finally:
            release.set()
        assert turn(t, "next-turn")[-1]["code"] == 0
        assert "late-result-qa" not in serialize(lab.calls[-1]["input"])


def test_disabled_hook_and_workspace_config(lab, tmp_path):
    log = plugin(lab, tmp_path, "allow")
    (lab.work / "config.toml").write_text(lab.cfg.read_text())
    lab.cfg.write_text(lab.cfg.read_text() + "enabled=false\n")
    lab.scripts.update(clock=lambda _: invoke("clock_now"))
    with lab.launch() as t:
        turn(t, "clock")
        assert not log.exists()
        t.send("/hooks qa\r")
        t.wait(lambda v: log.exists() and rows(log))
        turn(t, "clock")
        t.send("/hooks qa\r")
        t.wait(lambda v: rows(log)[-1]["event"] == "session_end")
        turn(t, "clock")
    assert [r["event"] for r in rows(log)] == [
        "session_start",
        "before_tool",
        "after_tool",
        "session_end",
    ]


def test_grant_is_scoped_and_revocable(lab, tmp_path):
    """Only the OS transport is fake. Exercise PTY, authorization and replay handling."""
    runner = tmp_path / "virtual_mac.py"
    runner.write_text("""import json, runpy
from pathlib import Path
from yoke import mac_native

def rpc(request):
    with Path(__file__).with_suffix(".log").open("a") as f:
        print(json.dumps(request), file=f)
    if request["op"] == "windows":
        return dict(pid=43, windows=[dict(window_id=7),dict(window_id=8)])
    if request["op"] == "observe":
        return dict(pid=43,window_id=request["window_id"],controls=[],stamp="fake")
    if request["op"] == "act":
        return dict(submitted=True)
    raise AssertionError(request["op"])

mac_native.rpc=rpc
runpy.run_module("yoke",run_name="__main__")
""")
    lab.cfg.write_text(
        lab.cfg.read_text() + '[computer]\nenabled=true\nnative=true\napps=["Calculator"]\n'
    )

    def observe(window_id=7, visual=False):
        return invoke("computer_window_observe", app="Calculator", window_id=window_id, visual=visual)

    lab.scripts.update(
        first=observe(),
        again=observe(),
        visual=observe(visual=True),
        other=observe(8),
        revoked=observe(),
    )
    with lab.launch(entry=[str(runner)]) as t:
        assert turn(t, "first", "a")[-1]["code"] == 0
        assert turn(t, "again")[-1]["code"] == 0
        frame = json.loads(lab.calls[-1]["input"][-1]["output"])["frame_id"]

        def focus():
            return invoke(
                "computer_window_act",
                frame_id=frame,
                action="focus",
                ref=0,
                text="",
                x=0,
                y=0,
                end_x=0,
                end_y=0,
            )

        lab.scripts.update(focus=focus(), replay=focus())
        assert turn(t, "focus", "y")[-1]["code"] == 0
        events = turn(t, "replay")
        assert any(r.get("status") == "stale_frame" for r in events)
        assert turn(t, "visual", "n")[-1]["code"] == 3
        assert turn(t, "other", "n")[-1]["code"] == 3
        t.send("/computer revoke\r")
        t.see("已撤销")
        assert turn(t, "revoked", "n")[-1]["code"] == 3
    log = rows(runner.with_suffix(".log"))
    assert [r["op"] for r in log if r["op"] != "windows"] == ["observe", "observe", "act"]
