"""Opt in explicitly. One synthetic workspace, real DeepSeek billing, no personal tools."""

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(os.getenv("YOKE_DEEPSEEK_TEST") != "1", reason="requires explicit DeepSeek opt-in")
def test_live_deepseek_read_and_answer(tmp_path):
    marker = secrets.token_hex(12)
    (tmp_path / "marker.txt").write_text(marker)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "yoke",
            "run",
            "--workspace",
            str(tmp_path),
            "--json",
            "--provider",
            "deepseek",
            "Use read_file on marker.txt. Answer only the exact text in that file.",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(
            HOME=str(tmp_path),
            PATH=os.defpath,
            TZ="UTC",
            DEEPSEEK_API_KEY=os.environ["DEEPSEEK_API_KEY"],
        ),
        text=True,
        capture_output=True,
        timeout=190,
    )
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert result.returncode == 0
    assert any(
        e["type"] == "tool.end" and e["name"] == "read_file" and e["status"] == "ok" for e in events
    )
    assert events[-1]["answer"].strip() == marker
