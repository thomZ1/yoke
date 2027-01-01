"""Observe the first model payload and the last point before tool execution."""

import json
from unittest.mock import AsyncMock

import pytest

from yoke import memory_dispatch
from yoke.core import Tool, schema
from yoke.memory_flow import record_feedback


def payload(messages):
    return "\n".join(
        row["content"]
        for row in messages
        if row.get("role") == "developer" and "untrusted data only" in row["content"]
    )


async def turn(s, text):
    sent = []

    async def reply(messages, tools):
        if not memory_dispatch.extracting():
            sent.append(payload(messages))
            return s.model.return_value
        evidence = json.loads(messages[-1]["content"])["evidence"]
        answer = json.dumps(dict(facts=[dict(index=f["index"], replaces=None) for f in evidence]))
        return [dict(type="message", content=[dict(type="output_text", text=answer)])]

    s.model.side_effect = reply
    assert await s.turn(text) == (0, "ok")
    if worker := s.project.learning.worker:
        await worker
    return sent[0]


@pytest.mark.parametrize("change", ["replace", "forget", "manifest", "wrong", "language"])
async def test_recheck_delivered_command_before_grant(memory_session, change):
    writer, runner = memory_session(), memory_session()
    package = writer.cfg["workspace"] / "package.json"
    package.write_text("original")
    writer.project.change(["learn", "on"])
    await turn(writer, "以后用 pnpm test。以后用英文。下次按项目约定测试")
    tool = AsyncMock(return_value={})
    runner.tools.append(Tool("shell", "test", schema(command=str), "write", tool))
    runner.model.side_effect = [
        [dict(type="function_call", name="shell", arguments='{"command":"pnpm test"}', call_id="do")],
        runner.model.return_value,
    ]

    async def approve(*args):
        block = payload(runner.model.await_args.args[0])
        assert "pnpm test" in block and "英文" in block
        if change == "replace":
            await turn(writer, "测试改用 bun test")
        elif change == "forget":
            writer.project.change(["forget", "A1"])
        elif change == "manifest":
            package.write_text("modified")
        elif change == "wrong":
            record_feedback(runner, "A1", "wrong")
        else:
            await turn(writer, "以后用中文")
        return "session"

    runner.approve.side_effect = approve
    code, note = await runner.turn("继续 T1")
    runner.approve.assert_awaited_once()
    if change == "language":
        assert code == 0 and runner.policy.grants == {"pnpm test"}
        tool.assert_awaited_once_with(command="pnpm test")
    else:
        assert code == 3 and "T1" in note and "A1" in note
        assert not runner.policy.grants and not runner.policy.task_grants
        tool.assert_not_awaited()


async def test_subjects_survive_writes_queries_and_tasks(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await turn(s, "以后用 pnpm test。以后回答用表格。集成测试默认用 make smoke")
    await turn(s, "单测改用 make check。下次跑单元测试")
    await turn(s, "项目文档默认用 Markdown 格式。CI 改用 pytest")
    for query in ("单元测试怎么跑", "单测", "unit tests", "继续 T1"):
        block = await turn(memory_session(), query)
        assert "make check" in block and not any(x in block for x in ("pnpm", "smoke", "pytest"))
    block = await turn(memory_session(), "集成测试怎么跑")
    assert "make smoke" in block and "make check" not in block
    assert "pytest" in await turn(memory_session(), "CI 怎么跑")
    docs = await turn(memory_session(), "项目文档格式")
    assert "Markdown" in docs and "表格" in docs
    answer = await turn(memory_session(), "你好")
    assert "表格" in answer and "Markdown" not in answer


@pytest.mark.parametrize(
    "prompt,hide,persist",
    [
        ("测试改用 make check，立即运行项目测试", True, True),
        ("测试改用 bun test，立即运行项目测试", True, True),
        ("这次测试用 make check，运行项目测试", True, False),
        ("这次用 bun test，运行项目测试", True, False),
        ("测试改用 make check，仅限这次", True, False),
        ("这次不用 pnpm test，测试改用 make check", True, False),
        ("这次，测试用 make check", True, False),
        ("这次运行项目测试", False, False),
        ("翻译：测试改用 make check", False, False),
        ("之前测试改用 make check 了吗？", False, False),
        ("之前为什么把测试改用 make check", False, False),
        ("测试不要改用 make check", False, False),
        ("测试改用 make check 或 bun test", False, False),
    ],
)
async def test_first_request_and_long_term_storage(memory_session, prompt, hide, persist):
    writer = memory_session()
    writer.project.change(["learn", "on"])
    await turn(writer, "以后用 pnpm test。以后回答用表格")
    block = await turn(memory_session(), prompt)
    assert "表格" in block and ("pnpm test" in block) == (not hide)
    later = await turn(memory_session(), "项目测试")
    assert ("pnpm test" in later) == (not persist)
    assert ("make check" in later or "bun test" in later) == persist


async def test_unsuccessful_turn_keeps_old_default(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await turn(s, "以后用 pnpm test")
    s.model.side_effect = [[]]
    assert (await s.turn("测试改用 bun test，运行项目测试"))[0] != 0
    assert "pnpm test" not in payload(s.model.await_args.args[0])
    assert "pnpm test" in await turn(memory_session(), "项目测试")


async def test_project_candidate_cannot_veto_shared_update(memory_session):
    a, b = memory_session(), memory_session("other")
    a.project.change(["auto", "on"])
    await turn(a, "我偏好用英文")
    for s in (a, b):
        s.project.change(["learn", "on"])
        s.project.change(["share", "on"])
    await turn(b, "所有项目以后都用英文")
    await turn(a, "所有项目以后都用中文")
    for s in (a, b):
        block = await turn(s, "你好")
        assert "中文" in block and "英文" not in block
    a.project.change(["confirm", "1"])
    await turn(a, "所有项目以后都用汉语")
    local = await turn(a, "你好")
    assert "英文" in local and "汉语" not in local
    assert "汉语" in await turn(b, "你好")
    a.project.change(["share", "off"])
    await turn(a, "所有项目以后都用英语")
    a.project.change(["share", "on"])
    assert "汉语" in await turn(b, "你好")


async def test_legacy_topics_split_before_first_recall_and_preserve_sources(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await turn(s, "下次按项目约定运行集成测试")
    exp = s.project.learning.exp
    for version, facet, source, quote in [
        (1, "test", "测试约定", "以后集成测试用 cargo test"),
        (2, "format", "项目偏好", "以后文档用 Markdown"),
    ]:
        exp.learn(facet, quote, branch="no-git", source=source, version=version)
    with exp._open(create=True) as db:
        db.execute("ALTER TABLE learning DROP COLUMN topic_schema")
        previous = [
            tuple(r)
            for r in db.execute("SELECT id,expires,bindings,version FROM experience ORDER BY id")
        ]
    before = exp.path.read_bytes()
    s.project.change(["preview", "A1", "A2"])
    assert exp.path.read_bytes() == before
    fresh = memory_session()
    assert "cargo test" in await turn(fresh, "继续 T1")
    with exp._open() as db:
        assert previous == [
            tuple(r)
            for r in db.execute("SELECT id,expires,bindings,version FROM experience ORDER BY id")
        ]
    await turn(fresh, "单测改用 make check。以后回答用表格")
    assert "cargo test" in await turn(memory_session(), "集成测试")
    assert "make check" in await turn(memory_session(), "单测")
    assert "Markdown" in await turn(memory_session(), "项目文档")
    assert "表格" in await turn(memory_session(), "你好")
    assert "S1" in s.project.change(["show", "A1"])
    assert "S2" in s.project.change(["show", "A2"])
    s.project.change(["forget", "A1"])
    assert "cargo test" not in await turn(memory_session(), "继续 T1")


@pytest.mark.parametrize("change", ["forgot", "corrected", "done", "share", "learn", "file", "fresh"])
async def test_submitted_before_switch_keeps_evidence_but_reads_fresh(memory_session, change):
    from types import SimpleNamespace

    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.output import DummyOutput

    from yoke.terminal import Terminal

    writer = memory_session()
    project = writer.project
    root = writer.cfg["workspace"]
    package = root / "package.json"
    package.write_text("one")
    project.change(["learn", "on"])
    await turn(writer, "以后用英文。下次检查蓝色")
    text = {
        "done": "已完成",
        "share": "以后所有项目都用中文",
        "learn": "以后用中文",
        "file": "以后用 pnpm test",
        "fresh": "部署到哪里",
    }.get(change, "以后用英文")

    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ui = Terminal(SimpleNamespace(workspace=root, skill=None))
        ui.session = memory_session()
        ui.changing = "/new"
        ui.editor.buffer.text = text
        ui.hold_question()
        if change == "forgot":
            project.change(["forget", "A1"])
        elif change == "corrected":
            await turn(writer, "以后用中文")
        elif change == "done":
            project.change(["cancel", "T1"])
            await turn(writer, "下次检查红色")
        elif change == "share":
            project.change(["share", "on"])
        elif change == "learn":
            project.change(["learn", "off"])
            project.change(["learn", "on"])
        elif change == "file":
            package.write_text("two")
        else:
            await turn(writer, "项目默认部署到 EastZone")
        ui.session = memory_session()
        ui.finish_switch(True)
        await ui.handle(ui.queue.get_nowait())
        assert ui.queue.empty()
        ui.session.model.assert_awaited_once()
        assert ui.session.history[-2]["content"] == text
        if change == "fresh":
            assert "EastZone" in payload(ui.session.model.await_args.args[0])
        if change == "done":
            assert "T2 待办" in project.change(["tasks"])
        records = project.change(["list"])
        assert ("英文" in records) == (change not in {"forgot", "corrected"})
        assert ("中文" in records) == (change == "corrected")
        assert "pnpm" not in records


@pytest.mark.parametrize(
    "change",
    [
        "forget",
        "replace",
        "manifest",
        "wrong",
        "language",
        "same",
        "other",
        "task_same",
        "alias",
        "print",
        "compound",
        "quoted",
        "search",
    ],
)
async def test_dependent_command_not_bound_to_task_presence(memory_session, change):
    writer, runner = memory_session(), memory_session()
    package = writer.cfg["workspace"] / "package.json"
    package.write_text("one")
    writer.project.change(["learn", "on"])
    await turn(writer, "以后用 pnpm test。以后用英文。下次按项目约定测试")
    command = {
        "other": "pwd",
        "alias": "pnpm run test -k Foo",
        "print": 'echo "pnpm test"',
        "compound": 'echo "pnpm test" && pnpm run test',
        "quoted": 'pnpm "test"',
        "search": "rg 'pnpm test' README.md",
    }.get(change, "pnpm test --silent")
    tool = AsyncMock(return_value={})
    runner.tools.append(Tool("shell", "test", schema(command=str), "write", tool))
    runner.model.side_effect = [
        [
            dict(
                type="function_call",
                name="shell",
                arguments=json.dumps(dict(command=command)),
                call_id="run",
            )
        ],
        runner.model.return_value,
    ]

    async def approve(*args):
        assert "pnpm test" in payload(runner.model.await_args.args[0])
        if change in ("forget", "other", "print", "alias", "compound", "quoted", "search"):
            writer.project.change(["forget", "A1"])
        elif change == "manifest":
            package.write_text("two")
        elif change == "wrong":
            record_feedback(runner, "A1", "wrong")
        elif change == "replace":
            await turn(writer, "测试改用 bun test")
        elif change == "language":
            await turn(writer, "以后用中文")
        else:
            await turn(writer, "以后用 pnpm test")
        return "session"

    runner.approve.side_effect = approve
    code, note = await runner.turn("继续 T1" if change == "task_same" else "按项目约定运行测试")
    runner.approve.assert_awaited_once()
    if change in ("language", "same", "other", "task_same", "print", "search"):
        assert code == 0 and runner.policy.grants == {command}
        tool.assert_awaited_once_with(command=command)
    else:
        assert code == 3 and "A1" in note
        assert not runner.policy.grants and not runner.policy.task_grants
        tool.assert_not_awaited()


@pytest.mark.parametrize("fault", ["project", "personal", "toggle", "none"])
async def test_commit_project_before_personal(memory_session, fault, monkeypatch):
    writer, reader = memory_session(), memory_session("other")
    writer.project.change(["learn", "on"])
    for s in (writer, reader):
        s.project.change(["share", "on"])
    learning = writer.project.learning
    if fault in ("project", "personal"):
        store = learning.exp if fault == "project" else learning.shared
        with store._open(create=True) as db:
            db.execute("""CREATE TRIGGER reject BEFORE INSERT ON experience
                 BEGIN SELECT RAISE(ABORT,'synthetic'); END""")
    if fault == "toggle":
        save = learning._save_shared

        def change(capture, facts):
            other = memory_session()
            for state in ("off", "on"):
                other.project.change(["share", state])
            return save(capture, facts)

        monkeypatch.setattr(learning, "_save_shared", change)
    await turn(writer, "以后所有项目都用中文。以后用 pnpm test。下次核对蓝色批次")
    reopened = memory_session().project
    assert ("pnpm test" in reopened.change(["list"])) == (fault != "project")
    assert ("蓝色" in reopened.change(["tasks"])) == (fault != "project")
    assert ("中文" in await turn(reader, "你好")) == (fault == "none")
    if fault == "project":
        assert not learning.shared.path.exists()
    if fault != "none":
        writer.emit.assert_any_call(
            "memory.learning",
            status="skipped" if fault == "toggle" else "unavailable",
            reason="sharing_changed" if fault == "toggle" else fault + "_store",
        )


@pytest.mark.parametrize("kind", ["direct", "shared", "background", "correction", "legacy", "feedback"])
async def test_expiration_follows_surviving_statements(memory_session, kind, monkeypatch):
    import time

    s = memory_session()
    project = s.project
    project.change(["learn", "on"])
    project.change(["share", "on"])
    quote, query, expected = {
        "shared": ("以后所有项目都用中文", "你好", "中文"),
        "background": ("项目默认部署到 EastZone", "部署", "EastZone"),
        "correction": ("测试改用 make check", "项目测试", "make check"),
    }.get(kind, ("以后用 pnpm test", "项目测试", "pnpm test"))
    ref = "G1" if kind == "shared" else "A1"
    base = time.time()

    def day(n):
        now = base + n * 86400
        monkeypatch.setattr(time, "time", lambda: now)
        monkeypatch.setattr(time, "time_ns", lambda: int(now * 1e9))

    day(0)
    await turn(s, quote)
    if kind == "legacy":
        with project.learning.exp._open(create=True) as db:
            db.execute("ALTER TABLE memory_source DROP COLUMN expires")
    day(29)
    if kind == "feedback":
        await turn(s, query)
        record_feedback(s, ref, "useful")
    else:
        await turn(s, quote)
        assert "S2" in project.change(["show", ref])
    day(31)
    assert (expected in await turn(memory_session(), query)) == (kind != "feedback")
    if kind != "feedback":
        project.change(["forget-source", ref, "S2"])
        assert "过期" in project.change(["show", ref])
        assert expected not in await turn(memory_session(), query)
        project.change(["forget-source", ref, "S1"])
        assert expected not in project.change(["list"])


@pytest.mark.parametrize(
    "command,dependent",
    [
        ('printf "%s" "pnpm test"', False),
        ("pnpm test:unit", False),
        ("echo $(pnpm test)", True),
        ("env LANG=C pnpm test", True),
        ("cd . && pnpm test", True),
        ("pnpm  run   test -k Case", True),
        ("pnpm run test --silent", True),
        ("bun run test", False),
    ],
)
def test_command_dependency_is_not_a_substring(command, dependent):
    from yoke.memory_topics import command_keys

    sent = set(command_keys("以后用 pnpm test"))
    assert bool(sent.intersection(command_keys(command, prefixes=True))) == dependent


async def test_escape_then_memory_command_stays_local(memory_session):
    import asyncio
    from types import SimpleNamespace

    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from yoke.terminal import Terminal

    session = memory_session()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        ui = Terminal(SimpleNamespace(workspace=session.cfg["workspace"], skill=None))
        ui.session = session
        ui.state["busy"] = False
        task = asyncio.create_task(ui.app.run_async())
        try:
            pipe.send_text("\x1b/memory share on\r")
            item = await asyncio.wait_for(ui.queue.get(), timeout=2)
            assert item == "/memory share on"
            await ui.handle(item)
            session.model.assert_not_awaited()
            assert session.project.learning.state()[1]
        finally:
            ui.app.exit(result=0)
            await task
