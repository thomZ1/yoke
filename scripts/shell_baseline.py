"""Measure the real hard-link preflight, not command runtime, on disposable trees."""

import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

from yoke import sandbox
from yoke.tools import ToolError


def measure(root, scratch, sizes=(0, 1000, 10000, 50000), repeats=11):
    rows = []
    count = 0
    for total in sizes:
        while count < total:
            group = root / str(count // 100)
            if count % 100 == 0:
                group.mkdir()
            (group / str(count)).touch()
            count += 1
        samples = []
        for _ in range(repeats + 1):
            start = time.perf_counter_ns()
            sandbox._check_links(root, skip_venv=True)
            samples.append((time.perf_counter_ns() - start) / 1e6)
        runs = samples[1:]
        rows.append(dict(files=count, median_ms=statistics.median(runs), samples_ms=runs))

    # A previous clean scan must never bless a subsequently created hard link.
    outside = scratch / "sentinel"
    outside.write_text("unchanged")
    (root / "late-link").hardlink_to(outside)
    try:
        sandbox._check_links(root, skip_venv=True)
    except ToolError as exc:
        if "hard-linked" not in str(exc):
            raise
    else:
        raise RuntimeError("Late hard link was accepted")
    return dict(
        platform=platform.platform(),
        python=sys.version.split()[0],
        warmups=1,
        files_per_directory=100,
        late_link_denied=True,
        results=rows,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "repo"
        root.mkdir()
        print(json.dumps(measure(root, Path(temp)), indent=2))
