"""Finder workflow through dispatch, substituting only launch and reveal UI."""

import asyncio
import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from yoke import mac_folders
from yoke.mac_documents import document_tools
from yoke.policy import Policy
from yoke.tools import Stop, dispatch

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Darwin renameatx_np")


@pytest.fixture
async def finder(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "existing").mkdir()
    (tmp_path / "old").mkdir()
    time.sleep(0.01)
    cfg = dict(workspace=root, computer=dict(apps=["Finder"]))
    tools = {t.name: t for t in document_tools(cfg)}
    session = SimpleNamespace(
        cfg=cfg,
        tools=list(tools.values()),
        external=[],
        tick=time.monotonic,
        emit=Mock(),
        pending={},
        verifier=None,
        history=[],
        uncertain=set(),
        unresolved=set(),
        approve=AsyncMock(return_value=True),
    )
    session.policy = Policy(session)
    reveal = Mock(return_value=True)
    workspace = SimpleNamespace(selectFile_inFileViewerRootedAtPath_=reveal)
    monkeypatch.setitem(
        sys.modules,
        "AppKit",
        SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace)),
    )
    child = SimpleNamespace(wait=AsyncMock(return_value=0))
    monkeypatch.setattr(
        "yoke.mac_documents.asyncio.create_subprocess_exec", AsyncMock(return_value=child)
    )

    async def call(tool="computer_name_new_folder", **args):
        request = dict(
            name=tool,
            call_id=str(len(session.history)),
            arguments=json.dumps(args or dict(name="renamed")),
        )
        assert await dispatch(session, request, tools, False)
        return json.loads(session.history[-1]["output"])

    await call("computer_open_item", app="Finder", path=".")
    session.approve.reset_mock()
    return root, call, session, reveal


async def test_success_and_single_use(finder):
    root, call, s, reveal = finder
    src = root / "new"
    src.mkdir()
    inode = src.stat().st_ino
    assert (await call())["renamed"]
    target = s.approve.await_args.args[-1]
    assert target["source"] == "new" and target["destination"] == "renamed"
    assert (root / "renamed").stat().st_ino == inode and not src.exists()
    assert [c.args for c in reveal.call_args_list] == [
        (str(root.resolve() / name), "") for name in ("new", "renamed")
    ]
    with pytest.raises(Stop):
        await call(name="again")


@pytest.mark.parametrize(
    "case", ["old", "symlink", "occupied", "nonempty", "ambiguous", "traversal", "hidden"]
)
async def test_preflight(finder, case):
    root, call, s, reveal = finder
    src = root / "new"
    if case == "old":
        (root.parent / "old").rename(src)
    elif case == "symlink":
        src.symlink_to(root.parent / "old")
    else:
        src.mkdir()
    if case == "nonempty":
        (src / "child").touch()
    if case == "ambiguous":
        (root / "other").mkdir()
    name = {"occupied": "existing", "traversal": "../escape", "hidden": ".git"}.get(case, "renamed")
    with pytest.raises(Stop, match="denied"):
        await call(name=name)
    assert src.exists() and not (root / "renamed").exists() and not (root.parent / "escape").exists()
    s.approve.assert_not_awaited()
    reveal.assert_not_called()


@pytest.mark.parametrize("case", ["refused", "files", "computer", "plan", "strict", "swap"])
async def test_changed_during_approval(finder, case):
    root, call, s, reveal = finder
    src = root / "new"
    src.mkdir()

    def approval(*args):
        if case == "swap":
            src.rename(root.parent / "moved")
            src.mkdir()
        elif case == "plan":
            s.policy.set_mode("plan")
        elif case == "strict":
            s.policy.set_sandbox("strict")
        elif case in ("files", "computer"):
            s.policy.disabled_plugins.add(case)
        return case != "refused"

    s.approve.side_effect = approval
    with pytest.raises(Stop, match="denied"):
        await call()
    s.approve.assert_awaited_once()
    assert src.exists() and not (root / "renamed").exists()
    reveal.assert_not_called()


async def test_destination_race(finder, monkeypatch):
    root, call, s, reveal = finder
    (root / "new").mkdir()
    rename = mac_folders._rename

    def race(fd, old, new):
        target = root / new
        target.mkdir()
        race.inode = target.stat().st_ino
        rename(fd, old, new)

    monkeypatch.setattr(mac_folders, "_rename", race)
    with pytest.raises(Stop, match="denied"):
        await call()
    assert (root / "new").exists() and (root / "renamed").stat().st_ino == race.inode
    reveal.assert_called_once_with(str(root.resolve() / "new"), "")


async def test_finder_writes_back_after_reveal(finder):
    root, call, s, reveal = finder
    src, dest = root / "new", root / "renamed"
    src.mkdir()
    inode = src.stat().st_ino

    def write_back(path, _):
        if path == str(dest.resolve()):
            asyncio.get_running_loop().call_later(0.1, dest.rename, src)
        return True

    reveal.side_effect = write_back
    with pytest.raises(Stop, match="unknown_effect"):
        await call()
    assert s.uncertain and src.stat().st_ino == inode and not dest.exists()
    assert reveal.call_count == 2
