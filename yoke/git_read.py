"""Fixed Git queries with a read-only process profile, including linked worktrees."""

from pathlib import Path

from .tools import ToolError

_QUERIES = {
    "git status",
    "git status --short",
    "git status -sb",
    "git status --porcelain",
    "git diff",
    "git diff --stat",
    "git diff --cached",
    "git diff --name-only",
    "git log",
    "git log --oneline",
}


def git_query(command):
    return command in _QUERIES


def readonly_git(root, command):
    dot = root / ".git"
    common = dot
    if dot.is_symlink():
        raise ToolError("denied", "Symlinked Git metadata")
    if dot.is_file():
        if dot.stat().st_size > 4096:
            raise ToolError("denied", "Invalid Git pointer")
        prefix, _, value = dot.read_text().strip().partition(": ")
        admin = (root / value).resolve()
        common = admin.parent.parent
        # Do not grant arbitrary directories named by a .git file.
        if (
            prefix != "gitdir"
            or common.name != ".git"
            or admin.parent.name != "worktrees"
            or (admin / "gitdir").read_text().strip() != str(dot)
            or (admin / "commondir").read_text().strip() != "../.."
        ):
            raise ToolError("denied", "Invalid linked worktree")
    elif not dot.is_dir():
        raise ToolError("denied", "Open a Git project at its root")
    binary = next(
        (
            p
            for p in (
                "/Library/Developer/CommandLineTools/usr/bin/git",
                "/Applications/Xcode.app/Contents/Developer/usr/bin/git",
                "/opt/homebrew/bin/git",
            )
            if Path(p).is_file()
        ),
        None,
    )
    if not binary:
        raise ToolError("denied", "Git executable not found")
    binary = str(Path(binary).resolve())
    args = command.split()[1:]
    if args[0] == "diff":
        args += [
            "--no-ext-diff",
            "--no-textconv",
            "--",
            ".",
            ":(exclude,icase,glob)**/.env*",
            ":(exclude,icase,glob)**/.venv/**",
            ":(exclude,icase,glob)**/.ssh/**",
            ":(exclude,icase,glob)**/.aws/**",
        ]
    if args[0] == "log":
        args += ["-20", "--no-show-signature"]
    return {"GIT": binary, "COMMON": common}, [
        binary,
        "--no-pager",
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "submodule.recurse=false",
        *args,
    ]
