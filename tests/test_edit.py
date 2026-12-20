"""Tool-level editing contracts. The CLI approval path is tested independently."""

import os

import pytest

from yoke.edit import edit_tools
from yoke.tools import ToolError


@pytest.fixture
def tools(tmp_path):
    return {t.name: t for t in edit_tools({"workspace": tmp_path})}


async def invoke(tool, **args):
    preview = tool.prepare(**args)
    result = await tool.handler(**args)
    assert preview["diff"] == result["diff"]
    return result["diff"]


async def test_create_multistep_undo(tools, tmp_path):
    path = tmp_path / "calc.py"
    diff = await invoke(tools["edit_file"], path=path.name, old="", new="x=1")
    assert diff.startswith("--- /dev/null") and path.stat().st_mode & 0o777 == 0o600
    diff = await invoke(tools["edit_file"], path=path.name, old="1", new="2")
    assert "-x=1" in diff and "+x=2" in diff
    assert diff == (await tools["file_diff"].handler(path=path.name))["diff"]
    assert path.read_text() == "x=2"
    with pytest.raises(ToolError):
        edit_tools({"workspace": tmp_path})[-1].prepare(path=path.name)
    await invoke(tools["rollback_file"], path=path.name)
    assert path.read_text() == "x=1"
    await invoke(tools["rollback_file"], path=path.name)
    assert not path.exists()


async def test_mixed_hunks_preserve_mode_and_crlf(tools, tmp_path):
    path = tmp_path / "a"
    original = "一\r\n二\r\n三\r\n四\r\n".encode()
    path.write_bytes(original)
    path.chmod(0o755)
    patch = "@@ -0,0 +1 @@\n+开头\n@@ -2,2 +3,1 @@\n-二\n 三\n@@ -4 +4 @@\n-四\n+末尾\n"
    await invoke(tools["apply_patch"], path="a", patch=patch)
    assert path.read_bytes() == "开头\r\n一\r\n三\r\n末尾\r\n".encode()
    await invoke(tools["rollback_file"], path="a")
    assert path.read_bytes() == original and path.stat().st_mode & 0o777 == 0o755


async def test_refuse_user_edits_during_approval_or_undo(tools, tmp_path):
    path = tmp_path / "a"
    path.write_text("foo\n")
    tool = tools["edit_file"]
    args = dict(path="a", old="foo", new="bar")
    tool.prepare(**args)
    path.write_text("foo # user\n")
    with pytest.raises(ToolError):
        await tool.handler(**args)
    assert path.read_text() == "foo # user\n"
    await invoke(tool, **args)
    path.write_text("newer")
    with pytest.raises(ToolError):
        tools["rollback_file"].prepare(path="a")
    assert path.read_text() == "newer"


@pytest.mark.parametrize(
    "patch",
    [
        "--- a/b\n+++ b/b\n@@ -1 +1 @@\n-abc\n+def\n",
        "@@ -1 +1 @@\n-abc\n+def\n@@ -1 +1 @@\n-abc\n+two\n",
        "@@ -1 +1 @@\n-wrong\n+def\n",
        "@@ -1,2 +1 @@\n-abc\n+def\n",
        "@@ -1 +3 @@\n-abc\n+def\n",
        "@@ -1 +1 @@\n abc\n",
        "@@ -1 +1 @@\n-abc\n+def\nextra\n",
    ],
)
def test_patch_fails_closed(tools, tmp_path, patch):
    path = tmp_path / "a"
    path.write_text("abc\n")
    with pytest.raises(ToolError):
        tools["apply_patch"].prepare(path="a", patch=patch)
    assert path.read_text() == "abc\n"


@pytest.mark.parametrize(
    "path",
    [
        ".GiT/config",
        ".venv/test",
        ".env.local",
        ".codex/conf",
        ".agents/q",
        ".aws/q",
        "../a",
        "/a",
        "link/a",
        "hard",
        "binary",
        "large",
        "overlap",
        "ansi",
    ],
)
def test_protected_targets(tools, tmp_path, path):
    (tmp_path / "a").write_text("ab")
    (tmp_path / "link").symlink_to(tmp_path)
    os.link(tmp_path / "a", tmp_path / "hard")
    (tmp_path / "binary").write_bytes(b"ab\0")
    (tmp_path / "large").write_text("ab" + "a" * 131072)
    (tmp_path / "overlap").write_text("ababa")
    (tmp_path / "ansi").write_text("ab\x1b[31m")
    old = "" if not (tmp_path / path).exists() else "aba" if path == "overlap" else "ab"
    with pytest.raises(ToolError):
        tools["edit_file"].prepare(path=path, old=old, new="z")


async def test_diff_can_be_reapplied_including_no_eol(tools, tmp_path):
    path = tmp_path / "demo.py"
    path.write_bytes(b"one\ntwo")
    diff = await invoke(tools["edit_file"], path=path.name, old="two", new="three")
    await invoke(tools["rollback_file"], path=path.name)
    await invoke(tools["apply_patch"], path=path.name, patch=diff)
    assert path.read_bytes() == b"one\nthree"


async def test_create_detects_directory_swap(tools, tmp_path):
    parent = tmp_path / "docs"
    parent.mkdir()
    tool = tools["edit_file"]
    args = dict(path="docs/a", old="", new="foo")
    tool.prepare(**args)
    parent.rename(tmp_path / "previous")
    parent.mkdir()
    with pytest.raises(ToolError):
        await tool.handler(**args)
    assert not (parent / "a").exists()


async def test_failed_publish_keeps_original(tools, tmp_path, monkeypatch):
    path = tmp_path / "only"
    path.write_text("old")

    def reject(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr("yoke.edit.os.replace", reject)
    with pytest.raises(ToolError):
        await invoke(tools["edit_file"], path="only", old="old", new="new")
    assert path.read_text() == "old"
    assert list(tmp_path.iterdir()) == [path]
