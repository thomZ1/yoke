"""Verify a caller-selected unittest in a temporary worktree."""

import re

from . import runner, sandbox
from .tools import ToolError

_SUMMARY = re.compile(
    r"^Ran ([1-9][0-9]*) tests? in [0-9]+(?:\.[0-9]+)?s\n\n?OK\n?\Z",
    re.MULTILINE,
)


def _snapshot(path):
    try:
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError("测试路径必须指向已有的非链接普通文件")
        return path.read_bytes()
    except OSError as exc:
        raise ValueError("无法读取测试文件") from exc


def _passed(result):
    # unittest.TextTestRunner writes to stderr; stdout may contain application logs.
    stderr = result.get("stderr", "")
    return (
        result.get("exit_code") == 0
        and not result.get("truncated")
        and len(re.findall(r"^Ran ", stderr, re.MULTILINE)) == 1
        and not re.search(r"^(?:FAILED|FAIL|ERROR|OK\s*\()|\.\.\. skipped\b", stderr, re.MULTILINE)
        and _SUMMARY.search(stderr) is not None
    )


async def verify_and_repair(tree, test, repair, emit) -> int:
    """Return the passing attempt. Only the caller knows whether the patch changed."""
    if not isinstance(test, str) or not re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.py", test):
        raise ValueError("测试路径必须为 tests/test_*.py")
    path = tree / test
    original = _snapshot(path)
    if not sandbox.available():
        raise ValueError("macOS 离线沙箱不可用")

    def check_test():
        if _snapshot(path) != original:
            raise ValueError("测试文件已被修改")

    for attempt in (1, 2):
        passed = False
        try:
            check_test()
            try:
                result = await runner.run(tree, command(test), timeout=60, read_only=True)
            except (OSError, ToolError) as exc:
                raise ValueError("沙箱无法执行测试") from exc
            finally:
                check_test()
            passed = _passed(result)
        finally:
            emit("worktree.verify", attempt=attempt, passed=passed)
        if passed:
            return attempt

        diagnostic = (
            f"{test} 验证失败，exit_code={result.get('exit_code')}\n"
            f"stderr:\n{result.get('stderr', '')[-1400:]}\n"
            f"stdout:\n{result.get('stdout', '')[-400:]}"
        )
        if attempt == 2:
            raise ValueError(diagnostic)
        await repair(diagnostic)


def command(test):
    if not re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.py", test):
        raise ValueError("仅支持 tests/test_*.py")
    return f"python3 -B -m unittest discover -s tests -p {test.split('/')[-1]} -v"
