"""CX5 / CX7: exercise real chat slash commands and inspect the loopback Responses wire."""

import secrets
import sqlite3
from contextlib import closing

import test_native_workflows_qa as qa

lab = qa.lab


def test_memory_candidate_to_correction(lab, tmp_path):
    (lab.work.parent / ".git/HEAD").write_text("ref: refs/heads/main\n")
    marker = secrets.token_hex(6)
    statement = f"我偏好中文回答 {marker}"

    with lab.launch("--session", "candidate") as terminal:

        def command(line, expected):
            terminal.send(line + "\r")
            terminal.see(expected)

        def ask(text, expected):
            events = qa.turn(terminal, text)
            assert events[-1]["code"] == 0
            # Prior dialogue may contain the statement. Only inspect the injected layer.
            injected = [r for r in lab.calls[-1]["input"] if r.get("role") == "developer"]
            assert (marker in qa.serialize(injected)) == expected
            assert any(e["type"] == "memory.recall" for e in events) == expected

        command("/memory auto on", "本会话自动提取候选 on")
        ask(statement, False)
        command("/memory list", "候选 来源")
        ask("用中文说明当前任务", False)
        command("/memory confirm 1", "已确认 #1")
        ask("请用中文总结", True)
        ask("继续", True)
        ask("Inventory unrelated task", False)
        ask("下一步", False)
        command("/memory feedback 1 wrong", "只能评价本轮实际召回")
        ask("中文", True)
        command("/memory feedback 1 wrong", "暂停召回")
        ask("继续", False)
        ask("中文", False)
        assert len(lab.calls) == 9

    (database,) = (tmp_path / ".local/state/yoke/memory").glob("*.sqlite3")
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT source,content,expires,wrong FROM experience").fetchall() == [
            ("用户偏好", statement, None, 1)
        ]
