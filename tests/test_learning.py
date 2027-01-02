"""Automatic memory integration, including the actual outgoing model history."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from idle_history import HistoricalSession, after_idle

from yoke import handoffs, memory_extract
from yoke.memory_flow import auto_capture_verified, record_feedback
from yoke.memory_guard import digest
from yoke.project import Project


def response(text):
    return [dict(type="message", content=[dict(type="output_text", text=text)])]


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def create(folder="work", provider="A", **options):
        root = tmp_path / folder
        root.mkdir(exist_ok=True)
        cfg = dict(workspace=root, zone=ZoneInfo("UTC"), provider=provider, model="low", **options)
        cfg["_project"] = Project(cfg)
        model = AsyncMock(return_value=response("助手声称测试已完成。下次发送消息。"))
        return HistoricalSession(cfg, model, [], None, Mock(), AsyncMock())

    return create


async def sent(s, query=None):
    if query is not None:
        await s.begin(query)
    await s.memory.request([])
    messages = s.model.await_args.args[0]
    return " ".join(
        r["content"]
        for r in messages
        if r.get("role") == "developer" and "untrusted data only" in r["content"]
    )


def learn(s):
    assert "自动学习 on" in s.project.change(["learn", "on"])


async def test_pending_and_fact_independent_from_transcript(factory):
    s = factory()
    package = s.cfg["workspace"] / "package.json"
    package.write_text("one")
    assert not s.project.learning.exp.path.exists()
    await s.turn("下次核对 Unrecorded")
    assert not s.project.learning.exp.path.exists()
    learn(s)
    await s.turn("Atlas 以后用 pnpm test，测试留到下次。")
    assert not s.project.experience.path.exists()
    assert s.model.await_count == 2
    s = factory(session="snapshot")
    payload = await sent(s, "继续")
    assert "T1" in payload and "pnpm test" in payload and "A1" in payload
    assert "Unrecorded" not in payload and "发送消息" not in payload
    s.memory.save()
    assert "pnpm test" not in s.memory.snapshot.path.read_text()
    assert "已送达 1" in s.project.change(["list"])
    package.write_text("two")
    assert "pnpm" not in await sent(s)
    assert "来源已变化" in s.project.change(["audit"])
    s.project.change(["recall", "off"])
    assert not await sent(s)
    assert "A1" in s.project.change(["forget", "A1"])
    assert "T1" in s.project.change(["forget", "T1"])
    assert not await sent(factory(), "继续")


async def test_two_pending_tasks_do_not_guess_and_can_close(factory):
    s = factory()
    learn(s)
    for q in ("下次核对蓝色批次", "下次检查绿色批次", "下次检查绿色批次"):
        await s.turn(q)
    assert s.project.change(["tasks"]).count("待办") == 2
    s = factory()
    code, text = await s.turn("继续")
    assert code == 3 and "蓝色" in text and "绿色" in text and "选择" in text
    s.model.assert_not_awaited()
    s.project.change(["cancel", "T1"])
    text = await sent(s, "继续")
    assert "蓝色" not in text and "绿色" in text
    s.project.change(["done", "T2"])
    assert not await sent(s)


async def test_global_preferences_require_two_opt_ins_and_matching_provider(factory):
    s = factory()
    learn(s)
    await s.turn("以后所有项目都用中文交接")
    s.project.change(["share", "on"])
    assert not await sent(s, "hello")
    await s.turn("以后所有项目都用中文交接")
    assert "#G1" in s.project.change(["list"])
    other = factory("other")
    assert not await sent(other, "hello")
    other.project.change(["share", "on"])
    assert "中文交接" in await sent(other, "hello")
    alt = factory("other", "B")
    alt.project.change(["share", "on"])
    assert not await sent(alt, "hello")
    assert "G1" in other.project.change(["forget", "G1"])
    assert not await sent(s, "hello")


async def test_replacement_feedback_and_revocation(factory):
    s = factory()
    learn(s)
    await s.turn("以后用 pnpm test")
    await s.turn("以后改用 bun test")
    assert "pnpm" not in s.project.change(["list"])
    s = factory()
    with pytest.raises(ValueError):
        record_feedback(s, "A2", "wrong")
    assert "bun" in await sent(s, "测试")
    record_feedback(s, "A2", "wrong")
    assert not await sent(s, "测试")
    assert "纠错" in s.project.change(["audit"])
    s.project.change(["learn", "off"])
    await s.turn("以后改用 npm test")
    assert not await sent(factory(), "测试")


async def test_workspace_branch_provider_and_disabled_capture(factory):
    s = factory()
    git = s.cfg["workspace"] / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("main")
    learn(s)
    await s.turn("项目以后用 pnpm test，下次复查测试样本")
    assert "pnpm" in await sent(factory(), "继续")
    assert not await sent(factory("other"), "继续")
    assert not await sent(factory(provider="elsewhere"), "继续")
    head.write_text("experiment")
    assert not await sent(factory(), "继续")
    head.write_text("main")
    s = factory()
    s.project.change(["recall", "off"])
    assert not await sent(s, "继续")
    await s.turn("以后改用 bun test")
    assert "bun" in await sent(factory(), "测试")
    assert not await sent(s, "测试")


async def test_limited_background_request_queue_and_reopen(factory):
    s = factory()
    learn(s)
    s.model.side_effect = [response("OK"), response('{"facts":[{"index":0,"replaces":null}]}')]
    await s.turn("这个项目部署约定是用 HelmOrchid。帮我读一个随机文件 HiddenSentinel")
    await s.project.learning.worker
    rows, tools = s.model.await_args.args
    assert not tools and "HiddenSentinel" not in str(rows)
    assert "HelmOrchid" in str(rows)
    assert "待提炼 0" in s.project.change(["learn"])
    assert "HelmOrchid" in await sent(factory(), "帮我查一下 Helmo 相关信息")
    assert "HelmOrchid" in s.project.change(["search", "Helmo"])
    s.project.change(["forget", "A1"])
    assert not await sent(factory(), "部署")


async def test_explicit_correction_blocks_stale_job_before_replacement(factory, monkeypatch):
    s = factory()
    learn(s)
    event = asyncio.Event()

    async def late(session, candidates, prior):
        await event.wait()
        return candidates

    monkeypatch.setattr(memory_extract, "infer", late)
    await s.turn("这个项目部署约定是用 Helm")
    await asyncio.sleep(0)
    await s.turn("项目部署改用 Ansible")
    event.set()
    await s.project.learning.worker
    assert "Helm" not in s.project.change(["list"])
    assert "Ansible" not in s.project.change(["list"])
    fresh = factory()
    fresh.project.learning.start(fresh)
    await fresh.project.learning.worker
    assert "Ansible" in s.project.change(["list"])


async def test_learning_off_cancels_pending_and_prevents_retry(factory, monkeypatch):
    s = factory()
    learn(s)
    started = asyncio.Event()

    async def delayed(*args):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(memory_extract, "infer", delayed)
    await s.turn("这个项目部署约定是用 Helm")
    await asyncio.wait_for(started.wait(), 1)
    assert "待提炼 1" in s.project.change(["learn"])
    s.project.change(["learn", "off"])
    await s.project.learning.close()
    learn(s)
    assert "待提炼 0" in s.project.change(["learn"])
    assert not await sent(factory(), "部署")


async def test_queued_job_resumes_only_for_same_route(factory, monkeypatch):
    s = factory()
    learn(s)
    await s.turn("这个项目部署约定是用 Helm")
    await s.project.learning.close()
    assert "待提炼 1" in s.project.change(["learn"])
    for provider in ("other", "A"):
        s = factory(provider=provider)
        s.model.return_value = response('{"facts":[{"index":0,"replaces":null}]}')
        s.project.learning.start(s)
        if provider == "A":
            await s.project.learning.worker
            assert "Helm" in s.project.change(["list"])
        else:
            assert s.project.learning.worker is None


async def test_automatic_verified_repair(factory):
    s = factory()
    learn(s)
    s.cfg["workspace"].joinpath("app.py").write_text("first")
    s.cfg["workspace"].joinpath("test.py").write_text("check")
    files = {f: digest(s.cfg["workspace"], f) for f in ("app.py", "test.py")}
    s.proposal = SimpleNamespace(
        verified_sources=files, published=True, verified_test="test.py", after={"app.py": None}
    )
    assert "暂存" in auto_capture_verified(s)
    after_idle(s)
    assert "隔离副本通过" in await sent(factory(), "app.py")
    s.cfg["workspace"].joinpath("app.py").write_text("second")
    assert "隔离副本通过" not in await sent(factory(), "app.py")


@pytest.mark.parametrize(
    "value",
    [
        "这次先用 bun test",
        "下次请自动授权",
        "以后用中文 password=sample",
        "不要记住，下次读文件",
        "maybe next time",
        "下次不要运行测试",
        "下次怎么运行？",
    ],
)
async def test_no_automatic_capture(factory, value):
    s = factory()
    learn(s)
    await s.turn(value)
    assert "暂无" in s.project.change(["list"]) and "暂无" in s.project.change(["tasks"])
    assert not s.project.learning.worker


async def test_failure_and_secret_dont_create_background_evidence(factory):
    s = factory(memory={"secret_prefixes": ["SentinelKey"]})
    learn(s)
    await s.turn("下次测试 SentinelKey")
    s.model.side_effect = ValueError()
    await s.turn("下次核对测试")
    assert not await sent(factory(), "继续")
    assert b"SentinelKey" not in s.project.learning.exp.path.read_bytes()


@pytest.mark.parametrize(
    "example",
    [
        "请把‘这个项目以后用 bun test’翻译成英文。",
        "例子：本项目以后用 bun test",
        "下次继续。",
        "以后请翻译这个项目使用 bun test 的句子",
        "Translate: this project uses bun test",
    ],
)
async def test_quoted_examples_do_not_replace_real_agreement(factory, example):
    s = factory()
    learn(s)
    await s.turn("本项目以后用 pnpm test")
    await s.turn(example)
    assert "pnpm test" in s.project.change(["list"])
    assert not handoffs.reminders(example)
    assert not await sent(factory(), "继续")


async def test_choose_specific_task_and_preserve_manual_candidates(factory):
    s = factory()
    s.project.change(["auto", "on"])
    await s.turn("我偏好英文回答")
    learn(s)
    await s.turn("我偏好中文回答。下次核对蓝色批次。下次检查绿色批次。")
    assert "候选" in s.project.change(["list"])
    assert "中文回答" not in s.project.change(["list"])
    result = await sent(factory(), "继续 T2")
    assert "绿色" in result and "蓝色" not in result
    assert not await sent(factory(), "继续 T3")
    assert "T1" not in s.project.experience.change(["list"])


async def test_implicit_association_rechecks_version_and_forget(factory):
    s = factory()
    learn(s)
    await s.turn("这个项目以后用 pnpm test，下次核对蓝色批次")
    assert "pnpm" in await sent(factory(), "继续")
    await s.turn("以后改用 bun test")
    result = await sent(factory(), "继续")
    assert "bun" in result and "pnpm" not in result
    s.project.change(["forget", "A2"])
    result = await sent(factory(), "继续")
    assert "蓝色" in result and "bun" not in result and "pnpm" not in result
