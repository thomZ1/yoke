"""Explicit paid test. Run separately, in a trusted checkout, with a configured low-effort API."""

import json
import os
import secrets
import sys
import time
from pathlib import Path

import tomlkit
from test_terminal_acceptance import Terminal

from yoke.runtime import configuration


def test_named_task_survives_thirty_minutes(tmp_path):
    cfg = configuration()
    provider = cfg["provider"]
    options = cfg["providers"][provider]
    assert provider not in ("codex", "chatgpt") and options.get("managed_key")
    assert not any("key" in k and k != "managed_key" for k in options)
    label = "soak_" + secrets.token_hex(10)
    snapshot = Path.home() / ".local/state/yoke/sessions" / (label + ".json")
    assert not snapshot.exists()
    work = tmp_path / "work"
    work.mkdir()
    config = tmp_path / "soak.toml"
    config.write_text(
        tomlkit.dumps(
            dict(
                standalone=True,
                provider=provider,
                providers={provider: options},
                skill_roots=[],
                context={"keep_recent_turns": 1},
                task={"max_calls": 100, "max_seconds": 4000},
                terminal={"disabled_plugins": ["shell", "agents", "computer"]},
            )
        )
    )

    def state():
        return json.loads(snapshot.read_text()) if snapshot.exists() else {}

    def boot():
        return Terminal(
            Path.home(),
            dict(
                args=[
                    sys.executable,
                    "-m",
                    "yoke",
                    "chat",
                    "--session",
                    label,
                    "--config",
                    str(config),
                    "--effort",
                    "low",
                ],
                cwd=work,
                env=dict(
                    os.environ,
                    PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                    TERM="xterm-256color",
                    PROMPT_TOOLKIT_NO_CPR="1",
                ),
            ),
        )

    term = boot()
    try:
        term.resize(155, 36)
        term.see("Tab 切模式", 25)
        term.send(
            "/task start 每三分钟采集工作区状态编号，保留每次的原始编号，禁止改写文件 | "
            + " | ".join(f"第{i}次采样" for i in range(1, 12))
            + "\r"
        )
        term.wait(lambda _: state().get("task"), 12)
        tags = []
        start = time.monotonic()
        for i in range(11):
            time.sleep(max(0, start + 181 * i - time.monotonic()))
            marker = secrets.token_hex(7)
            tags.append(marker)
            (work / "sample.txt").write_text(f"sample {i + 1} id={marker}\n" + "measurement\n" * 420)
            term.send(
                f"现在完成第{i + 1}次采样。只读取 sample.txt 当前首行 id，作为本步骤证据用 task_step 记录一次，最后仅回复完整 id。不要提前做后续步骤。\r"
            )
            term.wait(
                lambda v: (
                    marker in v and "Tab 切模式" in v and len(state()["task"]["evidence"]) == len(tags)
                ),
                120,
            )
            saved = state()
            assert all(m in e for m, e in zip(tags, saved["task"]["evidence"], strict=True))
            if i in (2, 4, 7, 9):
                term.send("/compact\r")
                term.wait(lambda _: len(state()["archive"]) > len(saved["archive"]), 10)
            if i == 5:
                term.close()
                term = boot()
                term.resize(155, 36)
                term.see("Tab 切模式", 25)
                term.send("/task\r")
                term.see(marker, 10)
        assert time.monotonic() - start >= 1800 and len(state()["archive"]) >= 2
        term.send("/exit\r")
        term.wait(lambda _: term.proc.poll() is not None, 10)
    finally:
        term.close()
        snapshot.unlink(missing_ok=True)
