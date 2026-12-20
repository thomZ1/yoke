"""Run pytest, preserving node IDs even on failures and comparing a Git baseline."""

import argparse
import json
import platform
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

import pytest


class Results:
    def __init__(self):
        self.nodes = {}
        self.subtests = Counter()

    def pytest_deselected(self, items):
        for item in items:
            self.nodes[item.nodeid] = "deselected"

    def pytest_collection_finish(self, session):
        for item in session.items:
            self.nodes[item.nodeid] = "not_run"

    def pytest_runtest_logreport(self, report):
        if hasattr(report, "context"):
            self.subtests[report.outcome] += 1
        if report.failed or (report.when != "teardown" and report.skipped):
            self.nodes[report.nodeid] = report.outcome
        elif report.when == "call" and self.nodes.get(report.nodeid) == "not_run":
            self.nodes[report.nodeid] = report.outcome


def compare(nodes, base):
    return dict(
        added=sorted(nodes.keys() - base.keys()),
        removed=sorted(base.keys() - nodes.keys()),
        selection_changed=sorted(
            key
            for key in nodes.keys() & base.keys()
            if (nodes[key] == "deselected") != (base[key] == "deselected")
        ),
    )


def baseline(ref, expression):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = root / "base.tar"
        subprocess.run(["git", "archive", "--output", str(archive), ref], check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(root / "repo", filter="data")
        subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--collect",
                "-m",
                expression,
                "--output",
                str(root / "results"),
            ],
            cwd=root / "repo",
            stdout=subprocess.DEVNULL,
            check=True,
        )
        return json.loads((root / "results/nodes.json").read_text())["nodes"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base")
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("reports"))
    parser.add_argument("-m", default="not live")
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd()))
    args.output.mkdir(parents=True, exist_ok=True)
    results = Results()
    flags = ["--collect-only"] if args.collect else ["--junitxml", str(args.output / "pytest.xml")]
    code = pytest.main(["-q", "-rs", "--tb=short", "-m", args.m, *flags], plugins=[results])
    data = dict(
        commit=None
        if args.collect
        else subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        python=platform.python_version(),
        platform=sys.platform,
        pytest=pytest.__version__,
        expression=args.m,
        exit_code=int(code),
        nodes=results.nodes,
        counts=Counter(results.nodes.values()),
        subtests=results.subtests,
        base=args.base,
        changes=None,
    )
    path = args.output / "nodes.json"
    path.write_text(json.dumps(data, indent=2, sort_keys=True))
    if args.base:
        data["changes"] = compare(results.nodes, baseline(args.base, args.m))
        path.write_text(json.dumps(data, indent=2, sort_keys=True))
        print("Node changes", {k: len(v) for k, v in data["changes"].items()})
    return code


if __name__ == "__main__":
    raise SystemExit(main())
