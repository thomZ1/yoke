"""Exercise the model-facing directory, the local menu and per-request skill hints."""

import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, dump
from yoke.local import SkillStore, local_tools


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "skills"

    def build(*, count=42, **context):
        for name in [*(f"helper-{i:02}" for i in range(count)), "zz-archive-checker"]:
            folder = root / name
            folder.mkdir(parents=True, exist_ok=True)
            description = (
                "查询私有登记簿，翻译。Inspect the onyx registry. Hint-7788" + " Offline only." * 9
                if name == "zz-archive-checker"
                else 'Compare "red" records, token \\r.\n' * 8
            )
            (folder / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: {json.dumps(description)}\n---\nBODY-8790"
            )
        cfg = dict(workspace=tmp_path, zone=ZoneInfo("UTC"), context=context)
        skills = SkillStore([root], pytest.fail)
        model = AsyncMock(
            return_value=[dict(type="message", content=[dict(type="output_text", text="ok")])]
        )
        return Session(cfg, model, local_tools(tmp_path, skills), skills, Mock(), AsyncMock())

    return build


def directory(s):
    return next(b for b in s.memory.prepare().blocks if b and b.source == "skills")


def test_budget_counts_nested_escaping_and_keeps_all_names(session):
    s = session()
    full = s.skills.index()
    listing = directory(s).text
    assert len(full) == 43 and all(name in listing for name in full)
    assert len(dump(listing).encode()) - 2 <= 3840
    assert "Hint-7788" not in listing and "Compare" in listing
    assert "BODY-8790" not in listing and not s.skills.loaded
    assert "Hint-7788" in s.skills.index()["zz-archive-checker"]
    assert directory(s).text == listing


@pytest.mark.parametrize(
    "query", ["帮我核对私有登记簿", "请翻译此表", "inspect the onyx registry", "$zz-archive-checker"]
)
async def test_omitted_description_matches_only_on_wire(session, query):
    s = session()
    first = s.history[0].copy()
    assert await s.turn(query) == (0, "ok")
    sent = s.model.await_args.args[0]
    assert first == sent[0] == s.history[0]
    assert "Hint-7788" in sent[-2]["content"] and sent[-1]["content"] == query
    assert "Hint-7788" not in dump(s.history) and "BODY-8790" not in dump(sent)
    assert not s.skills.loaded
    await s.begin("hello")
    assert "Hint-7788" not in dump(s.memory.prepare().history)
    await s.begin(query)
    s.policy.toggle_plugin("skills")
    assert "Hint-7788" not in dump(s.memory.prepare().history)


async def test_hint_does_not_revive_changed_skill(session, tmp_path):
    s = session()
    await s.begin("onyx registry")
    (tmp_path / "skills/zz-archive-checker/SKILL.md").unlink()
    assert "Hint-7788" not in dump(s.memory.prepare().history)


async def test_explicit_skill_still_loads_and_names_survive_tiny_windows(session):
    s = session(window_tokens=100)
    assert all(name in directory(s).text for name in s.skills.index())
    s.cfg["skill"] = "zz-archive-checker"
    await s.begin("do it")
    assert "BODY-8790" in dump(s.memory.prepare().history)


def test_small_directory_and_opt_out_keep_full_descriptions(session):
    s = session(count=1)
    assert dump(s.skills.index()) in directory(s).text
    s = session(compact_skill_index=False)
    assert dump(s.skills.index()) in directory(s).text


async def test_active_body_or_incidental_word_does_not_trigger_hint(session):
    s = session()
    await s.begin("Read the file and return only the identifier")
    assert "Hint-7788" not in dump(s.memory.prepare().history)
    await s.begin("查询物流订单")
    assert "Hint-7788" not in dump(s.memory.prepare().history)
    await s.begin("onyx registry")
    assert "Hint-7788" in dump(s.memory.prepare().history)
    s.history.append(
        dict(role="user", content=dump(s.skills.load("zz-archive-checker")), _yoke_skill=True)
    )
    sent = dump(s.memory.prepare().history)
    assert "BODY-8790" in sent and "Hint-7788" not in sent


async def test_explicit_name_outranks_shorter_prefix(tmp_path, session):
    path = tmp_path / "skills/zz-archive"
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text("---\nname: zz-archive\ndescription: WRONG_PREFIX\n---\nshort")
    s = session(count=2, window_tokens=100)
    await s.begin("请使用 $zz-archive-checker 技能")
    request = dump(s.memory.prepare().history)
    assert "Hint-7788" in request and "WRONG_PREFIX" not in request
