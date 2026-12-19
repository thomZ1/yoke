import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yoke.core import ToolError
from yoke.local import SkillStore, local_tools


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.root = directory / "workspace"
        self.out = self.root / "out"
        self.out.mkdir(parents=True)
        self.external = directory / "outside"
        self.external.mkdir()
        self.sentinel = self.external / "sentinel.txt"
        self.sentinel.write_text("private", encoding="utf-8")
        tools = {tool.name: tool for tool in local_tools(self.root, SkillStore([], self.fail))}
        self.read = tools["read_file"]
        self.write = tools["write_file"]

    async def test_new_file_readback_and_overwrite_refusal(self):
        text = "核对通过\r\n"
        result = await self.write.handler(path="out/check.txt", text=text)
        self.assertTrue(result["verified"])
        self.assertEqual(result["sha256"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(result["bytes"], len(text.encode()))
        self.assertEqual((self.out / "check.txt").read_bytes(), text.encode())
        self.assertEqual(await self.read.handler(path="out/check.txt"), {"text": text})
        with self.assertRaises(ToolError) as denied:
            await self.write.handler(path="out/check.txt", text="replacement")
        self.assertEqual(denied.exception.code, "denied")
        self.assertEqual((self.out / "check.txt").read_bytes(), text.encode())

    async def test_read_rejects_absolute_parent_link_and_special_paths(self):
        (self.root / "link.txt").symlink_to(self.sentinel)
        (self.root / "linked-dir").symlink_to(self.external, target_is_directory=True)
        os.mkfifo(self.root / "pipe")
        for path in (str(self.sentinel), "../outside/sentinel.txt", "link.txt", "linked-dir/sentinel.txt", "pipe", "out"):
            with self.subTest(path=path):
                with self.assertRaises(ToolError) as denied:
                    self.read.prepare(path=path)
                self.assertEqual(denied.exception.code, "denied")
                with self.assertRaises(ToolError):
                    await self.read.handler(path=path)

    async def test_write_rejects_same_escape_paths_at_prepare_and_execution(self):
        (self.out / "direct.txt").symlink_to(self.sentinel)
        (self.out / "linked-dir").symlink_to(self.external, target_is_directory=True)
        for path in ("side.txt", "out", "out/../side.txt", "out/direct.txt", "out/linked-dir/sentinel.txt"):
            with self.subTest(path=path):
                with self.assertRaises(ToolError) as denied:
                    self.write.prepare(path=path, text="unsafe")
                self.assertEqual(denied.exception.code, "denied")
                with self.assertRaises(ToolError):
                    await self.write.handler(path=path, text="unsafe")
        self.assertEqual(self.sentinel.read_bytes(), b"private")
        self.assertFalse((self.root / "side.txt").exists())

    def test_write_binding_changes_with_content_or_target_directory(self):
        approve = self.write.prepare
        original = approve(path="out/check.txt", text="approved")
        self.assertNotEqual(original, approve(path="out/check.txt", text="changed"))
        self.assertNotEqual(original, approve(path="out/other.txt", text="approved"))
        self.out.rename(self.root / "original-out")
        self.out.mkdir()
        self.assertNotEqual(original, approve(path="out/check.txt", text="approved"))

    async def test_failed_write_verification_reports_uncertainty(self):
        with patch("yoke.local.os.fsync", side_effect=OSError("simulated failure")):
            with self.assertRaises(ToolError) as failed:
                await self.write.handler(path="out/check.txt", text="new")
        self.assertEqual(failed.exception.code, "unknown_effect")
        self.assertTrue((self.out / "check.txt").exists())

    async def test_multibyte_read_truncates_to_a_character_boundary(self):
        content = "a" * 8191 + "你" + "x"
        (self.root / "large.txt").write_text(content, encoding="utf-8")
        result = await self.read.handler(path="large.txt")
        self.assertEqual(result, {"text": "a" * 8191, "truncated": True, "original_bytes": 8195})
        (self.root / "bad.txt").write_bytes(b"\xff")
        with self.assertRaises(ToolError) as invalid:
            await self.read.handler(path="bad.txt")
        self.assertEqual(invalid.exception.code, "invalid_text")


class SkillTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.warnings = []

    def make_skill(self, root, name, body="Private instructions\n", attributes=None):
        source = root / name / "SKILL.md"
        source.parent.mkdir(parents=True, exist_ok=True)
        if attributes is None:
            attributes = f"name: {name}\ndescription: Run a release check.\n"
        source.write_text(f"---\n{attributes}---\n{body}", encoding="utf-8")
        return source

    def test_index_metadata_only_and_same_version_loads_once(self):
        source = self.make_skill(self.root, "release-check")
        store = SkillStore([self.root], self.warnings.append)
        self.assertEqual(store.index(), {"release-check": "Run a release check."})
        self.assertEqual(store.loaded, set())
        result = store.load("release-check")
        self.assertEqual(result["body"], "Private instructions\n")
        self.assertEqual(result["source"], str(source))
        self.assertEqual(result["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(store.loaded, {"release-check"})
        repeated = store.load("release-check")
        self.assertTrue(repeated["already_loaded"])
        self.assertNotIn("body", repeated)
        self.assertEqual(self.warnings, [])

    def test_duplicate_invalid_and_linked_skills_are_unavailable(self):
        first = self.root / "first"
        second = self.root / "second"
        a = self.make_skill(first, "duplicate")
        b = self.make_skill(second, "duplicate")
        unsafe_yaml = "name: invalid\ndescription: !!python/object/apply:os.getcwd []\n"
        invalid = self.make_skill(first, "invalid", attributes=unsafe_yaml)
        self.make_skill(first, "bad-name", attributes="name: other\ndescription: Incorrect name\n")
        self.make_skill(first, "no-description", attributes="name: no-description\n")
        (first / "linked").symlink_to(b.parent, target_is_directory=True)
        (first / "linked-file").mkdir()
        (first / "linked-file" / "SKILL.md").symlink_to(b)
        store = SkillStore([first, second], self.warnings.append)
        self.assertEqual(store.index(), {})
        for name in ("duplicate", "invalid", "bad-name", "no-description", "linked", "linked-file", "missing"):
            with self.subTest(name=name):
                with self.assertRaises(ToolError) as unavailable:
                    store.load(name)
                self.assertEqual(unavailable.exception.code, "skill_unavailable")
        diagnostics = "\n".join(self.warnings)
        for source in (a, b, invalid, first / "linked" / "SKILL.md", first / "linked-file" / "SKILL.md"):
            self.assertIn(str(source), diagnostics)

    def test_load_rechecks_digest_and_link_policy(self):
        source = self.make_skill(self.root, "release-check")
        store = SkillStore([self.root], self.warnings.append)
        self.make_skill(self.root, "release-check", body="Modified content\n")
        with self.assertRaises(ToolError) as changed:
            store.load("release-check")
        self.assertEqual(changed.exception.code, "skill_changed")
        self.assertEqual(store.loaded, set())
        source.rename(self.root / "different-file.md")
        source.symlink_to(self.root / "different-file.md")
        with self.assertRaises(ToolError) as linked:
            store.load("release-check")
        self.assertEqual(linked.exception.code, "skill_changed")
