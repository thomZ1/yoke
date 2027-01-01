"""Use the subject of a convention, independently of its value or extraction path."""

import hashlib
import re
import shlex

PREFERENCES = {
    "language": r"中文|英文|英语|汉语|chinese|english",
    "format": r"表格|列表|markdown|(?<![.a-z])json(?![a-z])|\btables?\b|\bbullets?\b",
    "detail": r"简短|简洁|详细|concise|brief|detailed",
}
# Keep the existing default test key for unit tests and older project defaults.
TESTS = {"test", "integration_test"}
_PROJECT = {
    "ci": r"持续集成|(?<![a-z0-9_])ci(?![a-z0-9_])",
    "docs": r"文档|documentation|\bdocs?\b",
    "deploy": r"部署|上线|发布|deploy|release",
    "build": r"构建|编译|build|compile",
    "lint": r"格式化|静态检查|lint|ruff|prettier",
    "branch": r"分支|branch",
    "database": r"数据库|database|postgres|sqlite",
    "package": r"包管理|依赖管理|package manager",
    "integration_test": r"集成测试|integration[ -]+tests?",
    "test": r"测试|单测|(?<![a-z0-9_])tests?(?![a-z0-9_])",
}
_RUNNER = (
    r"(?<![a-z0-9_])(?:(?:pnpm|bun|npm|yarn|cargo|go)\s+(?:run\s+)?test|pytest|vitest|jest)(?![a-z0-9_])"
)


def test_commands(text: str) -> set[str]:
    """Include switches, paths and filters, preserving case for command identity."""
    extra = (
        r"(?<![a-z0-9_])(?:make\s+(?:check|smoke|verify|test)[a-z0-9_./-]*"
        r"|tox|python[0-9.]*\s+-m\s+unittest)(?![a-z0-9_])"
    )
    args = r"""(?:[ \t]+(?:'[^']+'|"[^"]+"|[a-z0-9_./:@=+-]+))*"""
    return set(re.findall("(?:" + _RUNNER + "|" + extra + ")" + args, text, re.I))


def _invocations(text):
    """Separate command positions from literal arguments, without running a shell."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    words = []
    for token in lexer:
        if re.fullmatch(r"[;&|()]+", token):
            if words:
                yield words
                words = []
        else:
            words.append(token)
    if words:
        yield words


def _executables(words):
    while words and (
        words[0] in ("env", "command", "exec", "time", "!")
        or re.match(r"^[a-zA-Z_][a-zA-Z_0-9]*=", words[0])
    ):
        words = words[1:]
    if not words:
        return
    words[0] = words[0].rsplit("/", 1)[-1]
    yield words
    if len(words) > 2 and (
        (re.fullmatch(r"python[0-9.]*", words[0]) and words[1] == "-m")
        or (words[0] in ("uv", "poetry") and words[1] == "run")
    ):
        yield words[2:]
    if words[0] in ("npx", "bunx"):
        yield words[1:]


def _command_words(text, shell):
    if shell and not any(mark in text for mark in ("$(", "`", "\n")):
        try:
            for words in _invocations(text):
                if words[0] in ("sh", "bash", "zsh", "/bin/sh", "/bin/bash", "/bin/zsh"):
                    break
                yield from _executables(words)
            else:
                return
        except ValueError:
            pass
    # Natural-language evidence and complex shell syntax retain the conservative scan.
    for command in test_commands(text):
        try:
            yield shlex.split(command)
        except ValueError:
            yield command.split()


def command_keys(text, *, prefixes=False):
    """Match additional flags only at execution. Never modify the actual grant key."""
    for words in _command_words(text, prefixes):
        if words and words[0] in ("pnpm", "npm", "yarn") and words[1:3] == ["run", "test"]:
            words = [words[0], *words[2:]]
        digest = hashlib.sha256()
        for word in words:
            digest.update(word.encode() + b"\0")
            if prefixes:
                yield digest.digest()
        if not prefixes:
            yield digest.digest()


def query_topics(text: str) -> set[str]:
    """Match multiple subjects, without counting the 'test' inside 'integration test' twice."""
    commands = test_commands(text)
    # Filters such as "pytest -k Build" are values, not a build convention.
    for command in commands:
        text = text.replace(command, " ")
    found = set()
    for key, pattern in _PROJECT.items():
        if re.search(pattern, text, re.I):
            found.add(key)
            if key == "integration_test":
                text = re.sub(pattern, " ", text, flags=re.I)
    if not found and commands:
        found.add("test")
    return found


def classify(clause):
    """A tool or format used by a named project subject does not set a general preference."""
    requested = query_topics(clause)
    subject = next((key for key in _PROJECT if key in requested), None)
    if subject:
        return subject, bool(subject in TESTS and re.search(_RUNNER, clause, re.I))
    for facet, pattern in PREFERENCES.items():
        if re.search(pattern, clause, re.I):
            return facet, True
    return None
