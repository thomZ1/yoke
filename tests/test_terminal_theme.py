"""Replay a mixed Chinese/English transcript on a real terminal stream."""

import re

from test_terminal_acceptance import launch as launch
from test_terminal_acceptance import terminal as terminal


def test_native_terminal_colors(terminal):
    t = terminal
    t.send("\t")
    t.see("Plan")
    t.ask("查询 Web 中国")
    t.send("/")
    t.see("Tab 补全")

    # Check the whole stream as well as the visible cells. A fresh screen
    # repaint must not hide a flash of fixed backgrounds on an earlier frame.
    for sgr in re.findall(rb"\x1b\[([0-9;]+)m", t.raw):
        for code in map(int, sgr.split(b";")):
            assert code != 7 and not 40 <= code <= 48 and not 100 <= code <= 107

    cells = [cell for row in t.screen.buffer.values() for cell in row.values()]
    assert all(cell.bg == "default" and not cell.reverse for cell in cells)
    chinese = [cell for cell in cells if cell.data == "询"]
    assert len(chinese) == 2 and all(cell.fg == "default" for cell in chinese)
    assert any(cell.data == "/" and cell.bold and cell.underscore for cell in cells)
