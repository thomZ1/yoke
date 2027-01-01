"""Offline wire and race checks with a private workspace and real Session loop."""

import asyncio
import json
from copy import deepcopy
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Tool, dump, schema
from yoke.effort import set_effort
from yoke.local import SkillStore, local_tools
from yoke.tasks import command


def answer(text="ok", phase=None):
    return [
        dict(
            type="message", role="assistant", phase=phase, content=[dict(type="output_text", text=text)]
        )
    ]


def call(cid, tool="probe_read", **args):
    return dict(type="function_call", call_id=cid, name=tool, arguments=dump(args))


@pytest.fixture
def create(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    skill = tmp_path / "skills/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\ndescription: Build report.\n---\nSKILL_RULE_44")

    def build(*responses, **options):
        config = (
            dict(
                workspace=tmp_path,
                provider="test",
                model="gpt-test",
                zone=ZoneInfo("UTC"),
                skill_roots=[str(tmp_path / "skills")],
            )
            | options
        )
        skills = SkillStore.from_config(config, pytest.fail)
        model = AsyncMock(side_effect=responses)
        handler = AsyncMock(return_value=dict(text="x" * 30000))
        probe = Tool("probe_read", "Synthetic snapshot", schema(), "read", handler, output_limit=32768)
        return Session(
            config,
            model,
            [*local_tools(tmp_path, skills), probe],
            skills,
            Mock(),
            AsyncMock(return_value=True),
        )

    return build


async def test_repeated_long_turn_restart_and_followup(create):
    """Run the ten-call probe twice. No marker is inferred from a cached loaded flag."""
    session = create(
        *([call(str(i))] for i in range(20)), answer(), session="project", skill="demo", max_steps=25
    )
    session.context(dict(role="reviewer", instructions="only inspect"))
    assert await session.turn("TASK_42") == (0, "ok")
    for request in session.model.await_args_list:
        text = dump(request.args[0])
        for marker in ["TASK_42", "SKILL_RULE_44", "local_date", "cwd", "only inspect"]:
            assert marker in text
        assert text.count("SKILL_RULE_44") == 1
    assert session.memory.compactions >= 2
    session.memory.save()
    resumed = create(answer(), session="project", skill="demo")
    resumed.memory.restore()
    assert resumed.skills.loaded == set()
    assert await resumed.turn("continue") == (0, "ok")
    body = dump(resumed.model.await_args.args[0])
    assert "already_loaded" in body and body.count("SKILL_RULE_44") == 1
    assert len(resumed.ids) == 20


async def test_load_tool_migrates_as_text_and_revalidates_on_change(create, tmp_path):
    s = create([call("one", "load_skill", name="demo")], answer("old" * 1000), answer())
    await s.turn("report")
    await s.turn("correction: do not publish")
    assert await s.memory.compact()
    assert not any("call_id" in row for row in s.history)
    assert s.skills.load("demo")["already_loaded"]
    assert "SKILL_RULE_44" in dump(s.memory.prepare().history)
    s.policy.disabled_plugins.add("skills")
    assert "SKILL_RULE_44" not in dump(s.memory.prepare().history)
    s.policy.disabled_plugins.clear()
    (tmp_path / "skills/demo/SKILL.md").write_text("changed")
    history = dump(s.memory.prepare().history)
    assert "skill_unavailable" in history
    assert "SKILL_RULE_44" not in history


async def test_legacy_marker_and_truncated_body_are_not_visibility(create):
    s = create(skill="demo", session="old")
    data = s.skills.load("demo")
    assert data == s.skills.load("demo")  # never appended to history
    del data["body"]
    s.history.extend(
        [
            dict(role="user", content=dump(dict(data, already_loaded=True))),
            dict(role="user", content="legacy"),
        ]
    )
    s.memory.save()
    path = s.memory.snapshot.path
    state = json.loads(path.read_text())
    del state["skill_tags"]
    path.write_text(dump(state))
    s = create(skill="demo", session="old")
    s.memory.restore()
    assert "SKILL_RULE_44" in dump(s.memory.prepare().history)
    s.history[1]["content"] = dump(dict(data, body="SKILL_"))
    assert not s.skills.load("demo").get("already_loaded")


async def test_preview_matches_envelope_and_has_no_side_effects(create):
    s = create(answer(), session="budget")
    command(s, ["start", "build | read | verify"])
    command(s, ["done", "file:41"])
    await s.begin("continue")
    s.model.payload = lambda rows, specs: dict(model="gpt-test", tools=specs, input=rows, store=False)
    before = deepcopy(s.history)
    stats = s.memory.stats()
    assert stats["bytes"] == sum(stats[k] for k in ("tools_bytes", "history_bytes", "protocol_bytes"))
    assert s.history == before and s.model.await_count == 0 and not s.skills.loaded
    await s.memory.request(s.request_specs())
    args = s.model.await_args.args
    assert "file:41" in dump(args[0]) and any(t["name"] == "task_step" for t in args[1])
    assert stats["bytes"] == len(dump(s.model.payload(*args)).encode())


async def test_native_marker_replaces_only_completed_prefix(create):
    s = create(answer("a" * 5000), answer(), session="native", skill="demo")
    s.native_compact_threshold = 2000
    await s.turn("new goal")
    markers = [
        dict(type="configuration_update", id="c"),
        dict(type="compaction", encrypted_content="opaque"),
    ]
    s.history.extend(markers)
    assert await s.turn("continue") == (0, "ok")
    history = s.model.await_args.args[0]
    assert [
        row for row in history if row.get("type") in ("configuration_update", "compaction")
    ] == markers
    text = dump(history)
    assert "new goal" in text and "SKILL_RULE_44" in text
    assert "Untrusted history" not in text and "a" * 5000 not in text
    assert s.model.await_count == 2


@pytest.mark.parametrize("conflict", [True, False])
async def test_semantic_merge_late_goal_and_tool_once(create, conflict):
    ready, release = asyncio.Event(), asyncio.Event()
    s = create(answer("decision in report.md " * 500), answer(), context=dict(semantic_compact=True))
    await s.turn("original")
    await s.turn("correction: only read")

    async def summarize(history, specs):
        assert not specs and "report.md" in dump(history)
        ready.set()
        await release.wait()
        return answer("Decision saved in report.md, verify later.", "final_answer")

    s.model.side_effect = summarize
    job = asyncio.create_task(s.memory.compact())
    await asyncio.wait_for(ready.wait(), 2)
    if conflict:
        s.history[2]["content"] = "changed prefix"
    late = [
        dict(role="user", content="changed goal"),
        call("late"),
        dict(type="function_call_output", call_id="late", output="unseen result"),
    ]
    s.history.extend(late)
    before = deepcopy(s.history)
    release.set()
    assert await job is not conflict
    if conflict:
        assert s.history == before
    else:
        text = dump(s.history)
        assert "verify later" in text and "correction: only read" in text
        assert s.history[-3:] == late and text.count("unseen result") == 1
        assert text.count("changed goal") == 1


@pytest.mark.parametrize("bad", [RuntimeError(), [call("forbidden")], answer("partial", "commentary")])
async def test_summary_failure_uses_only_deterministic_excerpts(create, bad):
    s = create(answer("evidence " * 1000), answer(), bad, context=dict(semantic_compact=True))
    await s.turn("start")
    await s.turn("continue")
    assert await s.memory.compact()
    assert "Untrusted history excerpts" in dump(s.history) and "evidence" in dump(s.history)
    assert not s.ids and not any(i.get("type") == "function_call" for i in s.history)


def test_snapshot_closes_interrupted_search_without_dispatch(create):
    s = create(session="search")
    search = dict(type="tool_search_call", execution="client", call_id="id", arguments={"query": "x"})
    s.pending = {"id": search}
    s.history.append(search)
    s.memory.save()
    saved = json.loads(s.memory.snapshot.path.read_text())
    assert saved["history"][-1] == dict(
        type="tool_search_output", call_id="id", execution="client", status="completed", tools=[]
    )
    assert s.history[-1] == search


async def test_background_summary_runs_while_main_loop_continues_and_can_be_cancelled(create):
    s = create(answer("evidence " * 1000), context=dict(semantic_compact=True))
    assert (await s.turn("topic"))[0] == 0
    await s.begin("continue")
    specs = s.request_specs()
    s.memory.window = int(s.memory.prepare(specs).weight / (3 * 0.65))
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def blocking_model(history, specs):
        if specs:
            await asyncio.wait_for(started.wait(), 1)
            return answer("normal reply")
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    s.model.side_effect = blocking_model
    before = deepcopy(s.history)
    items, _ = await s.memory.request(specs)
    assert items == answer("normal reply")
    await s.memory.close()
    assert cancelled.is_set() and s.history == before and not s.memory.job


async def test_over_limit_first_attempts_local_reduction(create):
    s = create(answer("x" * 20_000), answer(), context=dict(semantic_compact=True))
    await s.turn("preserve constraints")
    s.cfg["context_bytes"] = 10_000
    assert await s.turn("continue") == (0, "ok")
    assert s.memory.compactions == 1 and s.model.await_count == 2
    assert s.memory.stats()["bytes"] < 10_000
    s.cfg["context_bytes"] = 10
    assert await s.turn("continue") == (5, "context_limit")
    assert s.model.await_count == 2
    assert any(
        c.args == ("context.limit",) and c.kwargs["limit_bytes"] == 10 for c in s.emit.call_args_list
    )


async def test_background_handoff_survives_in_place_effort_switch(create):
    s = create(context=dict(semantic_compact=True), skill="demo")
    finished = asyncio.Event()
    requests = []

    async def wire(history, specs):
        if not specs:
            finished.set()
            return answer("Use evidence.md and check remaining work.", "final_answer")
        requests.append((s.model.effort, history))
        if len(requests) == 1:
            return answer("evidence.md " * 1000)
        if len(requests) == 2:
            await asyncio.wait_for(finished.wait(), 1)
        return answer("done")

    s.model.side_effect = wire
    set_effort(s, "low")
    assert (await s.turn("task: verify only"))[0] == 0
    s.memory.window = int(s.memory.prepare().weight / (3 * 0.60))
    assert await s.turn("latest constraint: no network") == (0, "done")
    set_effort(s, "high")
    assert await s.turn("continue") == (0, "done")
    assert [effort for effort, _ in requests] == ["low", "low", "high"]
    text = dump(requests[-1][1])
    for marker in (
        "task: verify only",
        "latest constraint: no network",
        "check remaining work",
        "SKILL_RULE_44",
        "local_date",
        "cwd",
    ):
        assert marker in text
    assert s.memory.compactions == 1


@pytest.mark.parametrize("skill", [None, "demo"])
async def test_user_skill_json_survives_compact_and_restart(create, skill):
    s = create(session="literal", skill=skill, context=dict(keep_recent_turns=1, window_tokens=500))
    data = s.skills.read("demo")
    text = dump(dict(data, body="MY_LITERAL_USER_JSON"))
    await s.begin(text)
    s.history.append(dict(role="assistant", content="x" * 10000))
    await s.begin("inspect the previous json")
    s.history.append(dict(role="assistant", content="x" * 10000))
    await s.begin("continue")
    assert await s.memory.compact()
    s.memory.save()
    restored = create(session="literal", skill=skill)
    restored.memory.restore()
    for session in (s, restored):
        rows = session.memory.prepare().history
        assert rows.count(dict(role="user", content=text)) == 1
        assert all("_yoke_skill" not in row for row in rows)
        assert ("SKILL_RULE_44" in dump(rows)) == bool(skill)
